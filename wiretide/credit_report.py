"""Generate the credit-shaping boundary report and the short beat sheet.

Usage:
    python3 -m wiretide.credit_report SCENARIO.json --out DIR --name NAME
    python3 -m wiretide.credit_report --beat SCENARIO.json --out DIR --name BEAT

The report is evidence-driven: it renders the engine's own credit ledger,
merged port chronology, three-condition start checks and per-beat snapshots.
It also measures wall time of one complete parse+replay+report build so the
handoff-machine 2-second contract can be checked directly.
"""
import argparse
import json
import time
from pathlib import Path

from wiretide.analysis.outcomes import outcomes
from wiretide.analysis.report import credit_ledger
from wiretide.fabric.topology import describe_fabric
from wiretide.gates.clock import Clock
from wiretide.engine.replay import Replay
from wiretide.exchange.codec import encode
from wiretide.scenario import parse_scenario

PHASE_LABEL = {
    'pause-start': '停顿开始（本类门关闭，信用冻结）',
    'pause-end': '停顿结束（门重新开放，恢复累计）',
    'credit-zero': '信用回到零（边界两侧数值保留）',
    'idle-reset': '空闲队列正信用归零',
    'debit-complete': '发送扣减完成',
}

KIND_ORDER = {'enqueue': 0, 'credit': 1, 'drop': 2, 'send': 3, 'delivered': 4}


def build_result(raw):
    scenario = parse_scenario(raw)
    replay = Replay(scenario)
    events = replay.run()
    frames, totals = outcomes(scenario, events)
    result = {'title': scenario.title, 'horizon': scenario.horizon,
              'ports': describe_fabric(scenario.ports),
              'frames': frames, 'events': events, 'credit': credit_ledger(events),
              'totals': totals}
    return scenario, replay, result


def measure_report(raw):
    started = time.perf_counter()
    scenario = parse_scenario(raw)
    from wiretide.analysis.report import report
    result = report(scenario)
    elapsed_ms = (time.perf_counter() - started) * 1000
    return result, elapsed_ms


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------

def _credit_line(event):
    phase = event['credit_phase']
    at = event['at']
    head = f'| {at} | {event["port"]} / c{event["class"]} | {PHASE_LABEL.get(phase, phase)} |'
    if phase == 'pause-start':
        return head + (f' 信用={event["credit"]}；条目 {event["slot"]} 区间 '
                       f'[{event["window_start"]},{event["window_end"]}) |')
    if phase == 'pause-end':
        return head + (f' 停顿自 {event["pause_start"]} 起共 {event["paused_us"]} µs；'
                       f'恢复时信用={event["credit"]}；条目 {event["slot"]} '
                       f'[{event["window_start"]},{event["window_end"]}) |')
    if phase == 'credit-zero':
        side = '恰好为零' if event.get('exact') else '整数步长越过零'
        mode = '空闲负债恢复' if event.get('mode') == 'idle' else '拥塞等待累计'
        return head + (f' {mode}；{event["gain"]}/µs 累计 {event["open_us"]} µs；'
                       f'边界左侧 t={at - 1} 信用={event["credit_before"]}，'
                       f't={at} 信用={event["credit_after"]}（{side}）；'
                       f'条目 {event["slot"]} [{event["window_start"]},{event["window_end"]}) |')
    if phase == 'idle-reset':
        return head + f' {event["credit_before"]} → {event["credit_after"]}（{event.get("reason", "")}） |'
    if phase == 'debit-complete':
        return head + (f' 帧 {event.get("frame_id")}；扣减率 {event["debit_rate"]}/µs × '
                       f'{event["duration"]} µs；信用 {event["credit_before"]} → '
                       f'{event["credit_after"]}'
                       + ('（触下限）' if event.get('clamped') else '') + ' |')
    return head + ' |'


def _port_chronology(result, port_name):
    rows = [e for e in result['events'] if e.get('port') == port_name]
    rows.sort(key=lambda e: (e['at'], KIND_ORDER.get(e['kind'], 9),
                             e.get('frame') or '', e.get('credit_phase') or ''))
    lines = []
    for e in rows:
        if e['kind'] == 'credit':
            lines.append('- `%7s` 信用 %s' % (e['at'], _credit_brief(e)))
        elif e['kind'] == 'enqueue':
            extra = f'，队列 {e["queued_bytes"]} B（此前 {e["prior_bytes"]}）'
            if 'credit_at_enqueue' in e:
                extra += f'，入队信用 {e["credit_at_enqueue"]}，信用就绪预测 {e.get("credit_ready_at")}'
            lines.append(f'- `{e["at"]:>7}` 入队 {e["frame"]}（c{e["class"]}）{extra}；'
                         f'门窗判定 {e["gate_reason"]}，门最早 {e["gate_earliest"]}')
        elif e['kind'] == 'send':
            w = e['window']
            line = (f'- `{e["at"]:>7}` 发送 {e["frame"]}（c{e["class"]}）'
                    f'[{e["at"]},{e["end"]})，下一跳到达 {e["arrival"]}；'
                    f'授权门窗 周期{w["cycle"]}/条目{w["slot"]} '
                    f'[{w["start"]},{w["end"]})，可用截止 {w["usable_until"]}，'
                    f'开放 {w["open"]}；发后队列 {e["queued_bytes"]} B')
            if 'credit_before' in e:
                line += (f'；信用三条件：起算信用 {e["credit_before"]} ≥ 0，'
                         f'扣减 {e["credit_debit_rate"]}×{e["end"] - e["at"]} → '
                         f'{e["credit_after"]}，信封 [{e["credit_lower"]},{e["credit_upper"]}]')
            lines.append(line)
        elif e['kind'] == 'drop':
            lines.append(f'- `{e["at"]:>7}` 丢弃 {e["frame"]}（c{e["class"]}）：'
                         f'已等候 {e["queued_bytes"]} B + 新帧 {e["octets"]} B > 预算 {e["capacity"]} B')
    return lines


def _credit_brief(e):
    phase = e['credit_phase']
    if phase == 'pause-start':
        return f'停顿开始 c{e["class"]} @{e["at"]} 信用={e["credit"]}'
    if phase == 'pause-end':
        return f'停顿结束 c{e["class"]} @{e["at"]}（停 {e["paused_us"]} µs）信用={e["credit"]}'
    if phase == 'credit-zero':
        return (f'归零 c{e["class"]} @{e["at"]}：{e["credit_before"]}→{e["credit_after"]}'
                f'（{"精确" if e.get("exact") else "越界"}）')
    if phase == 'idle-reset':
        return f'空闲归零 c{e["class"]} @{e["at"]}：{e["credit_before"]}→0'
    if phase == 'debit-complete':
        return f'扣减完成 c{e["class"]} {e.get("frame_id")} @{e["at"]}：{e["credit_before"]}→{e["credit_after"]}'
    return phase


def render_boundary_markdown(raw, result, elapsed_ms, time_limit):
    out = []
    out.append(f'# 信用整形边界报告 · {result["title"]}')
    out.append('')
    out.append(f'- 回放时限：0–{result["horizon"]} µs；帧 {len(result["frames"])} 个；'
               f'事件 {len(result["events"])} 条，信用流水 {len(result["credit"])} 条')
    verdict = '通过' if elapsed_ms <= time_limit * 1000 else '超时'
    out.append(f'- 单次 parse+replay+report 墙钟：**{elapsed_ms:.1f} ms** '
               f'（交班机合同 ≤ {time_limit:.0f} s：{verdict}）')
    out.append('- 时间单位均为整微秒，信用为整数单位，速率为信用单位/µs。')
    out.append('')
    out.append('## 1. 信用队列配置（仅列出启用 credit 的队列）')
    out.append('')
    shaped = [(p, k, c) for p in result['ports'] for k, c in sorted(p['credit'].items(), key=lambda x: int(x[0]))]
    if not shaped:
        out.append('本场景没有启用信用整形的队列。')
    out.append('| 出口 | 类别 | 增长率 gain | 发送扣减率 debit | 下限 lower | 上限 upper | 初始信用 |')
    out.append('| --- | --- | --- | --- | --- | --- | --- |')
    for port, kind, cfg in shaped:
        out.append(f'| {port["port"]} | {kind} | {cfg["gain"]} | {cfg["debit"]} | '
                   f'{cfg["lower"]} | {cfg["upper"]} | 0 |')
    out.append('')
    out.append('规则：拥塞等待且本类条目开放时按 gain 累计；发送期间按 debit 扣减；'
               '关门且未在发时冻结（停顿起止入帐）；空闲队列正信用立即归零；'
               '空闲负债仅在本类开门时向零恢复并钳到 0；开传须同时满足信用非负、线空闲、'
               '整帧能放入当前条目的可用区间（起点+帧时长 ≤ 条目末端−保护带）。')
    out.append('')
    out.append('## 2. 信用边界流水（同刻事件、停顿起止、边界两侧数值）')
    out.append('')
    out.append('| 时刻 µs | 出口/类 | 事件 | 证据 |')
    out.append('| --- | --- | --- | --- |')
    for event in result['credit']:
        out.append(_credit_line(event))
    if not result['credit']:
        out.append('| — | — | 无信用事件 | — |')
    out.append('')
    for port in result['ports']:
        if not port['credit']:
            continue
        out.append(f'## 3. 出口 `{port["port"]}` 端口明细（按真实时刻排序）')
        out.append('')
        budget = '、'.join(f'类别 {kind} {bytes_} B'
                           for kind, bytes_ in sorted(port['queue_bytes'].items(),
                                                       key=lambda item: -int(item[0])))
        out.append(f'线速 {port["rate_mbps"]} Mb/s，传播 {port["propagation"]} µs，'
                   f'门表周期 {port["cycle"]} µs、相位 {port["phase"]}；'
                   f'队列预算：{budget}。')
        out.append('')
        out.extend(_port_chronology(result, port['port']))
        out.append('')
    out.append('## 4. 帧结果')
    out.append('')
    out.append('| 帧 | 类别 | 状态 | 释放 | 期限 | 到达 | 余量 |')
    out.append('| --- | --- | --- | --- | --- | --- | --- |')
    for frame in result['frames']:
        arrival = frame['arrival'] if frame['arrival'] is not None else '—'
        slack = frame['slack'] if frame['slack'] is not None else '—'
        out.append(f'| {frame["id"]} | c{frame["class"]} | {frame["status"]} | '
                   f'{frame["release"]} | {frame["deadline"]} | {arrival} | {slack} |')
    out.append('')
    out.append('## 5. 复核指引')
    out.append('')
    out.append('- 同一时刻的到达、信用边界与发送按“先全部到达/入队，再按类别优先级仲裁”处理；'
               '表中同刻多行即同刻证据。')
    out.append('- “信用回到零”行给出 t−1 与 t 两侧整数；若归零时刻落在当前条目可用截止之后，'
               '第 3 节的发送行将显示真正授权窗口属于下一条目/下一周期，这就是必须继续等待的原因。')
    out.append('- 等待间隙中其他类别的发送行证明出口未空闲：严格优先级只在各自队首满足全部条件时选择。')
    return '\n'.join(out) + '\n'


def render_beat_markdown(raw, scenario, replay, result):
    clock_ports = {name: Clock(p.table) for name, p in scenario.ports.items()}
    out = ['# 短对照逐拍表 · ' + result['title'], '',
           f'时限 0–{result["horizon"]} µs；每一行是议程的一个拍点（同刻归集）。',
           '拍点状态为该时刻全部到达与仲裁完成后的快照；信用边界事件若在稍后拍点补记，'
           '仍按其真实 `at` 出现在信用流水里。', '']
    for beat in replay.beats:
        t = beat['at']
        out.append(f'## 拍 t={t} µs')
        if beat['arrivals']:
            out.append('- 同刻到达/跳次：' + '；'.join(f'{a["frame"]}@hop{a["hop"]}' for a in beat['arrivals']))
        if beat['ready']:
            out.append('- 唤醒参与仲裁的出口：' + '、'.join(beat['ready']))
        for name, state in beat['ports'].items():
            clock = clock_ports[name]
            window = clock.locate(t)
            usable = window.usable_until
            out.append(f'- 出口 `{name}`：门 周期{window.cycle}/条目{window.index} '
                       f'[{window.start},{window.end}) 保护后可用截止 {usable}，'
                       f'开放 {sorted(window.slot.classes)}；线 free_at={state["free_at"]}，'
                       + (f'正在发送 {state["active"]["frame"]} c{state["active"]["class"]} '
                          f'[{state["active"]["start"]},{state["active"]["end"]})'
                          if state['active'] else '线空闲'))
            for kind, qs in state['queues'].items():
                if qs['depth'] == 0 and kind not in state['meters']:
                    continue
                meter = state['meters'].get(kind)
                meter_text = ''
                if meter:
                    pause = f'，停顿自 {meter["pause_start"]}' if meter['pause_start'] is not None else ''
                    meter_text = f'；信用 {meter["credit"]}（模式 {meter["mode"]}{pause}，计量到 {meter["at"]}）'
                out.append(f'  - 队列 c{kind}：队首 {qs["head"] or "空"}，深度 {qs["depth"]}，'
                           f'等候 {qs["used"]} B{meter_text}')
        new_credit = [e for e in beat['events'] if e['kind'] == 'credit']
        if new_credit:
            out.append('- 本拍产生/补记的信用证据：')
            for e in sorted(new_credit, key=lambda e: (e['at'], e['credit_phase'])):
                out.append(f'  - `{e["at"]}` {_credit_brief(e)}')
        sends = [e for e in beat['events'] if e['kind'] == 'send']
        for e in sends:
            w = e['window']
            out.append(f'- 本拍开传 {e["frame"]} c{e["class"]}：[{e["at"]},{e["end"]})，'
                       f'授权窗 条目{w["slot"]} [{w["start"]},{w["end"]})/可用截止 {w["usable_until"]}'
                       + (f'，信用 {e["credit_before"]}→{e["credit_after"]}' if 'credit_before' in e else ''))
        if not beat['arrivals'] and not beat['ready'] and not beat['events']:
            out.append('- （无）')
        out.append('')
    out.append('## 信用边界流水（按真实时刻）')
    out.append('')
    out.append('| 时刻 | 出口/类 | 事件 | 证据 |')
    out.append('| --- | --- | --- | --- |')
    for event in result['credit']:
        out.append(_credit_line(event))
    out.append('')
    return '\n'.join(out) + '\n'


def write_outputs(raw, out_dir, name, time_limit=2.0, beats=False):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result, elapsed_ms = measure_report(raw)
    (out_dir / f'{name}.report.json').write_bytes(encode(result))
    markdown = render_boundary_markdown(raw, result, elapsed_ms, time_limit)
    (out_dir / f'{name}.boundary.md').write_text(markdown, encoding='utf-8')
    beat_markdown = None
    if beats:
        scenario, replay, _ = build_result(raw)
        beat_markdown = render_beat_markdown(raw, scenario, replay, result)
        (out_dir / f'{name}.beats.md').write_text(beat_markdown, encoding='utf-8')
    return {'name': name, 'elapsed_ms': round(elapsed_ms, 2),
            'time_limit_s': time_limit, 'within_limit': elapsed_ms <= time_limit * 1000,
            'events': len(result['events']), 'credit_events': len(result['credit']),
            'json': str(out_dir / f'{name}.report.json'),
            'markdown': str(out_dir / f'{name}.boundary.md'),
            'beats': str(out_dir / f'{name}.beats.md') if beat_markdown else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description='生成帧汐信用整形边界报告')
    parser.add_argument('scenario', help='场景 JSON 路径')
    parser.add_argument('--out', default='credit-replay/generated', help='输出目录')
    parser.add_argument('--name', default=None, help='产物名（默认取场景文件名）')
    parser.add_argument('--time-limit', type=float, default=2.0, help='单次回放报告时限（秒）')
    parser.add_argument('--beats', action='store_true', help='同时生成逐拍表')
    args = parser.parse_args(argv)
    raw = json.loads(Path(args.scenario).read_text(encoding='utf-8'))
    name = args.name or Path(args.scenario).stem
    summary = write_outputs(raw, args.out, name, args.time_limit, args.beats)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not summary['within_limit']:
        raise SystemExit(f'回放报告耗时 {summary["elapsed_ms"]} ms 超过 {args.time_limit} s 合同')


if __name__ == '__main__':
    main()
