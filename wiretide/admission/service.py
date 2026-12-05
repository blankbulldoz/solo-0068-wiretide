"""Joint admission orchestration: solo probes, bounded enumeration, verdict.

The entry returns one of three top-level verdicts:

* ``admitted``      - at least one finite offset table passes every hard check
                       with complete evidence; the recommended table carries the
                       resolved scenario and full hop evidence;
* ``infeasible``     - every candidate combination was evaluated and each has
                       a decisive exclusion with key exit evidence;
* ``undetermined``   - the candidate range or the compute budget cannot yield
                       a conclusion (budget cap, or a combo whose frames remain
                       unresolved beyond the verification horizon).

Frames still unfinished at the cutoff are listed explicitly in each combo's
``cutoff`` block instead of being silently dropped from the verdict.
"""
from wiretide.analysis.comparison import compare_frames
from wiretide.analysis.report import report
from wiretide.admission.contract import (ADMISSION_VERSION, build_scenario_raw,
                                         iter_combinations, offset_label,
                                         parse_admission)
from wiretide.admission.evidence import (classify_existing, classify_new_stream,
                                         contention_summary, cutoff_disposition,
                                         failure_evidence, frame_rows,
                                         reconstruct_queues)
from wiretide.exchange.codec import digest
from wiretide.scenario import parse_scenario

VERDICT_ADMITTED = 'admitted'
VERDICT_INFEASIBLE = 'infeasible'
VERDICT_UNDETERMINED = 'undetermined'

REASON_FOUND = 'joint-combination-found'
REASON_NONE = 'no-feasible-combination'
REASON_BUDGET = 'combination-budget'
REASON_RANGE = 'verification-range'
REASON_NO_VIABLE_CANDIDATE = 'input-range'


def _plan_summary(plan):
    return {
        'version': ADMISSION_VERSION,
        'streams': [
            {'id': stream.id, 'class': stream.traffic_class, 'bytes': stream.octets,
             'deadline': stream.deadline, 'path': list(stream.path),
             'period': stream.period, 'count': stream.count,
             'candidates': list(stream.candidates),
             'viable_candidates': list(stream.viable),
             'range_excluded_candidates': list(stream.range_excluded)}
            for stream in plan.streams],
        'space_size': plan.space_size,
        'max_combinations': plan.max_combinations,
    }


def evaluate_run(pairs, result, base_rows, horizon, new_ids):
    """Evaluate one concrete joint replay against the admission guarantees."""
    rows = frame_rows(result)
    violations = []
    inconclusive = []
    all_slacks = {}
    new_frames = []
    for stream, _offset in pairs:
        new_violations, pending, slacks = classify_new_stream(stream, rows)
        violations.extend(new_violations)
        inconclusive.extend(pending)
        all_slacks.update(slacks)
        for identity, slack in slacks.items():
            row = rows[identity]
            new_frames.append({'id': identity, 'status': row['status'],
                               'release': row['release'], 'deadline': row['deadline'],
                               'arrival': row['arrival'], 'slack': slack})

    existing_violations, existing_diffs = classify_existing(base_rows, rows)
    violations.extend(existing_violations)

    waits, drops = reconstruct_queues(result['events'])
    cutoff = cutoff_disposition(result, horizon, new_ids)

    slack_values = [value for value in all_slacks.values() if value is not None]
    min_slack = min(slack_values) if slack_values else None
    sum_slack = sum(slack_values) if slack_values else None

    if violations:
        decision = 'fail'
    elif inconclusive:
        decision = 'inconclusive'
    else:
        decision = 'pass'

    first_failure = None
    if violations:
        first_failure = failure_evidence(result, violations[0], waits, drops)

    return {
        'decision': decision,
        'totals': result['totals'],
        'new_frames': new_frames,
        'min_new_slack': min_slack,
        'sum_new_slack': sum_slack,
        'violations': violations,
        'existing_changes': existing_diffs,
        'inconclusive_frames': inconclusive,
        'cutoff': cutoff,
        'contention': contention_summary(new_ids, waits, drops),
        'first_failure': first_failure,
    }


def _solo_probe(base_raw, base_rows, horizon, stream, offset):
    raw = build_scenario_raw(base_raw, ((stream, offset),))
    result = report(parse_scenario(raw))
    evaluation = evaluate_run(((stream, offset),), result, base_rows, horizon,
                              {stream.id})
    return {
        'stream': stream.id, 'offset': offset,
        'decision': evaluation['decision'],
        'min_new_slack': evaluation['min_new_slack'],
        'violations': [{'code': item['code'], 'frame': item['frame'],
                        'detail': item['detail']} for item in evaluation['violations']],
        'inconclusive_frames': evaluation['inconclusive_frames'],
    }


def _combo_public(index, offset_map, label, pairs, raw, evaluation, solo_pass):
    return {
        'index': index,
        'offsets': dict(offset_map),
        'label': label,
        'decision': evaluation['decision'],
        'solo_all_pass': solo_pass,
        'conflict': evaluation['decision'] == 'fail' and solo_pass,
        'min_new_slack': evaluation['min_new_slack'],
        'sum_new_slack': evaluation['sum_new_slack'],
        'totals': evaluation['totals'],
        'new_frames': evaluation['new_frames'],
        'violations': evaluation['violations'],
        'inconclusive_frames': evaluation['inconclusive_frames'],
        'cutoff': evaluation['cutoff'],
        'contention': evaluation['contention'],
        'first_failure': evaluation['first_failure'],
        'scenario': raw,
        'scenario_checksum': digest(raw),
    }


def evaluate_admission(value) -> dict:
    request = parse_admission(value)
    plan = request.plan
    horizon = request.base_scenario.horizon
    base_report = report(request.base_scenario)
    base_rows = frame_rows(base_report)
    new_ids = {stream.id for stream in plan.streams}
    ids = plan.offset_ids()

    response = {
        'version': ADMISSION_VERSION,
        'verdict': None,
        'reason': None,
        'input_checksum': digest(value),
        'base': {
            'title': request.base_scenario.title,
            'horizon': horizon,
            'ports': base_report['ports'],
            'totals': base_report['totals'],
            'frames': base_report['frames'],
            'scenario_checksum': digest(request.base_raw),
        },
        'plan': _plan_summary(plan),
        'solo': [],
        'combos': [],
        'conflicts': [],
        'recommended': None,
        'undetermined': None,
        'summary': '',
    }

    # ---- Solo probes: each new stream at each given candidate alone. ----
    solo_pass = {}
    for stream in plan.streams:
        for offset in stream.viable:
            probe = _solo_probe(request.base_raw, base_rows, horizon, stream, offset)
            response['solo'].append(probe)
            solo_pass[(stream.id, offset)] = probe['decision'] == 'pass'
        for excluded in stream.range_excluded:
            response['solo'].append({
                'stream': stream.id, 'offset': excluded['offset'],
                'decision': 'range-excluded', 'min_new_slack': None,
                'violations': [{'code': 'candidate-range', 'frame': stream.id,
                               'detail': excluded}],
                'inconclusive_frames': []})
            solo_pass[(stream.id, excluded['offset'])] = False

    space = plan.space_size
    response['plan']['space_size'] = space

    # ---- Range with no evaluable candidate at all. ----
    if space == 0:
        response['verdict'] = VERDICT_UNDETERMINED
        response['reason'] = REASON_NO_VIABLE_CANDIDATE
        response['undetermined'] = {
            'reason': REASON_NO_VIABLE_CANDIDATE,
            'message': '所有给定首发偏移都无法在固定回放范围内展开新流，不能给出联合结论',
            'space_size': 0, 'budget': plan.max_combinations, 'evaluated': 0,
        }
        response['summary'] = '未判定：候选偏移均超出回放范围（见各流 range_excluded_candidates）。'
        return response

    # ---- Compute budget gate: exhaustive search must fit the declared bound. ----
    if space > plan.max_combinations:
        response['verdict'] = VERDICT_UNDETERMINED
        response['reason'] = REASON_BUDGET
        response['undetermined'] = {
            'reason': REASON_BUDGET,
            'message': f'候选组合空间 {space} 超过本次验算预算 {plan.max_combinations}，'
                       f'未枚举联合组合；可收窄候选或提高 limits.max_combinations（上限 2048）',
            'space_size': space, 'budget': plan.max_combinations,
            'evaluated': 0, 'remaining': space,
        }
        response['summary'] = (f'未判定：组合空间 {space} 组超出预算 '
                               f'{plan.max_combinations} 组，未做联合枚举；'
                               f'单流探针已完成 {len(response["solo"])} 项。')
        return response

    # ---- Exhaustive joint enumeration. ----
    public_combos = []
    reports_by_index = {}
    for index, offset_map, pairs in iter_combinations(plan):
        label = offset_label(offset_map, ids)
        raw = build_scenario_raw(request.base_raw, pairs)
        scenario = parse_scenario(raw)
        result = report(scenario)
        reports_by_index[index] = result
        evaluation = evaluate_run(pairs, result, base_rows, horizon, new_ids)
        solo_all_pass = all(solo_pass[(stream.id, offset)]
                           for stream, offset in pairs)
        public = _combo_public(index, offset_map, label, pairs, raw,
                               evaluation, solo_all_pass)
        public_combos.append(public)

    response['combos'] = public_combos
    response['plan']['search_complete'] = True
    response['plan']['evaluated'] = len(public_combos)

    conflicts = [combo for combo in public_combos if combo['conflict']]
    response['conflicts'] = [
        {'index': combo['index'], 'label': combo['label'],
         'offsets': combo['offsets'], 'min_new_slack': combo['min_new_slack'],
         'first_failure_code': combo['first_failure']['code'] if combo['first_failure'] else None,
         'first_failure_frame': combo['first_failure']['frame'] if combo['first_failure'] else None,
         'contention': combo['contention'][:6]}
        for combo in conflicts]

    passes = [combo for combo in public_combos if combo['decision'] == 'pass']
    inconclusive = [combo for combo in public_combos if combo['decision'] == 'inconclusive']
    failed = [combo for combo in public_combos if combo['decision'] == 'fail']

    if passes:
        ranked = sorted(
            passes,
            key=lambda combo: (-(combo['min_new_slack'] or 0),
                               -(combo['sum_new_slack'] or 0),
                               tuple(combo['offsets'][sid] for sid in ids)))
        chosen = ranked[0]
        chosen_report = reports_by_index[chosen['index']]
        response['verdict'] = VERDICT_ADMITTED
        response['reason'] = REASON_FOUND
        response['recommended'] = {
            'index': chosen['index'], 'label': chosen['label'],
            'offsets': chosen['offsets'],
            'min_new_slack': chosen['min_new_slack'],
            'sum_new_slack': chosen['sum_new_slack'],
            'scenario': chosen['scenario'],
            'scenario_checksum': chosen['scenario_checksum'],
            'report': chosen_report,
            'comparison_vs_baseline': compare_frames(base_report, chosen_report),
            'cutoff': chosen['cutoff'],
            'new_frames': chosen['new_frames'],
        }
        response['summary'] = (
            f'准入通过：推荐偏移 {chosen["label"]}；新流全部按时，最小期限余量 '
            f'{chosen["min_new_slack"]} µs；已有流无新增丢弃/晚到且送达帧余量不变。'
            f'共枚举 {len(public_combos)} 组：通过 {len(passes)}、排除 {len(failed)}、'
            f'范围未决 {len(inconclusive)}；其中单流均可行而联合冲突 {len(conflicts)} 组。')
        return response

    if inconclusive:
        response['verdict'] = VERDICT_UNDETERMINED
        response['reason'] = REASON_RANGE
        response['undetermined'] = {
            'reason': REASON_RANGE,
            'message': '没有任何组合同时满足全部硬条件，且存在截止时仍未到期限判定点的'
                       '新流帧；固定回放范围不足以判定这些组合',
            'space_size': space, 'budget': plan.max_combinations,
            'evaluated': len(public_combos), 'remaining': 0,
            'inconclusive': [{'index': combo['index'], 'label': combo['label'],
                               'inconclusive_frames': combo['inconclusive_frames'],
                               'cutoff': combo['cutoff']} for combo in inconclusive],
        }
        response['summary'] = (
            f'未判定：{len(failed)} 组有决定性排除证据，{len(inconclusive)} 组因验算范围'
            f'不足（截止时仍在途/排队且期限晚于时限）不能结论。')
        return response

    response['verdict'] = VERDICT_INFEASIBLE
    response['reason'] = REASON_NONE
    response['undetermined'] = None
    response['summary'] = (
        f'无可行组合：{space} 组候选偏移已全部验算并排除，每组均带关键出口证据'
        f'（首条排除见 combos[*].first_failure）；其中单流单独可行、联合相互挤占的'
        f'冲突组合 {len(conflicts)} 组。')
    return response
