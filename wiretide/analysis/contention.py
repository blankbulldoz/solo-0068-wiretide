"""Cross-run contention attribution backed only by facts present in the two replays.

The analysis never invents a cause.  For a frame whose outcome changed between two
replays it reconstructs, for every hop on both sides, the queue state, the rivals
that occupied or queued for the same egress, and the gate facts.  Each candidate
contention chain is classified as uniquely supported (the shared facts rule out
every alternative) or ambiguous (more than one explanation survives), and every
fact that would be required to settle the case but falls outside the replay
horizon is reported as an explicit missing fact instead of being guessed.
"""
from wiretide.contracts import InputError

# Attribution classes used by both the API and the desk UI.
CLASSES = {
    'contention': '竞争顺序变化',
    'propagation-only': '仅传播时间变化（无竞争归因）',
    'deadline-only': '仅期限承诺变化（无竞争归因）',
    'path-only': '仅路径变化（无竞争归因）',
    'capacity': '队列容量变化',
    'gate': '门表变化',
    'release': '释放计划变化',
    'rate': '线速变化',
    'frame-absent': '帧仅在一侧回放中出现',
    'undetermined': '回放截止前证据不足',
    'unchanged': '两侧回放无分歧',
}

_TIMING_FIELDS = ('enqueue_at', 'send_at', 'send_end', 'next_arrival', 'gate_earliest')


def _frame_map(result):
    return {row['id']: row for row in result['frames']}


def _event_index(result):
    """Index events by frame and by (frame, hop); hops are 1-based in the journal."""
    by_frame = {}
    for event in result['events']:
        by_frame.setdefault(event['frame'], []).append(event)
    by_hop = {}
    for identity, events in by_frame.items():
        for event in events:
            if event['port'] is not None:
                by_hop[(identity, event['hop'])] = event
    return by_frame, by_hop


def _sends_for(result, identity, port):
    return [event for event in result['events']
            if event['frame'] == identity and event['port'] == port and event['kind'] == 'send']


def _rival_snapshot(result, target, at, port, send_at=None):
    """Rivals sharing the egress: line holders across the wait plus queued frames.

    ``at`` is the target's enqueue time.  When the target later starts sending, the
    frame holding the line at that arbitration moment is the decisive rival and is
    recorded separately from frames merely queued alongside the target.
    """
    rivals = []
    seen = set()

    def add(identity, state, **fields):
        if identity == target or identity in seen:
            return
        seen.add(identity)
        record = next((event for event in result['events']
                       if event['frame'] == identity and event['port'] == port
                       and event['kind'] == 'enqueue'), None)
        rivals.append({'frame': identity,
                       'class': fields.pop('class', record['class'] if record else None),
                       'state': state,
                       'enqueue_at': fields.pop('enqueue_at',
                                                record['at'] if record else None),
                       **fields})

    # Every frame that held the line up to the target's own start is a direct blocker.
    for send in result['events']:
        if send['kind'] != 'send' or send['port'] != port or send['frame'] == target:
            continue
        if send['at'] < at:
            continue
        if send_at is not None and send['at'] > send_at:
            continue
        add(send['frame'], 'line-holder', send_end=send['end'],
            send_window=send['window'])
    # Frames that shared the same backlog between the target's enqueue and its own
    # send start.  Those that started earlier held the line; those that start later
    # lost the arbitration and were pushed back, which is exactly the reordered rival.
    for event in result['events']:
        if event['port'] != port or event['kind'] != 'enqueue' or event['frame'] == target:
            continue
        identity = event['frame']
        later_send = next((send for send in _sends_for(result, identity, port)
                           if send['at'] >= event['at']), None)
        overlaps = event['at'] <= (send_at if send_at is not None else at)
        if not overlaps:
            continue
        if later_send is None:
            add(identity, 'queued', queued_bytes=event['queued_bytes'])
        elif later_send['at'] <= at:
            add(identity, 'sent-before-enqueue', send_end=later_send['end'],
                send_window=later_send['window'])
        elif send_at is not None and later_send['at'] <= send_at:
            add(identity, 'line-holder', send_end=later_send['end'],
                send_window=later_send['window'])
        else:
            add(identity, 'lost-arbitration', queued_bytes=event['queued_bytes'])
    rivals.sort(key=lambda item: (item['enqueue_at'] if item['enqueue_at'] is not None
                                  else 10 ** 12, item['frame']))
    return rivals


def _hop_facts(identity, hop_index, port, result):
    events = [event for event in result['events']
              if event['frame'] == identity and event['port'] == port]
    enqueue = next((event for event in events if event['kind'] == 'enqueue'), None)
    if enqueue is None:
        return None
    send = next((event for event in events if event['kind'] == 'send'), None)
    facts = {
        'hop': hop_index, 'port': port, 'enqueue_at': enqueue['at'],
        'class': enqueue['class'], 'queued_bytes': enqueue['queued_bytes'],
        'line_free_at': enqueue['line_free_at'], 'gate_reason': enqueue['gate_reason'],
        'gate_earliest': enqueue['gate_earliest'],
        'rivals': _rival_snapshot(result, identity, enqueue['at'], port,
                                  send['at'] if send else None),
    }
    if send is not None:
        facts.update(send_at=send['at'], send_end=send['end'],
                     next_arrival=send['arrival'], window=send['window'])
    drop = next((event for event in events if event['kind'] == 'drop'), None)
    if drop is not None:
        facts.update(dropped_at=drop['at'], capacity=drop.get('capacity'),
                     queued_at_drop=drop.get('queued_bytes'))
    return facts


def _hop_chains(result, frame_row):
    return [facts for hop_index, port in enumerate(frame_row['path'], start=1)
            if (facts := _hop_facts(frame_row['id'], hop_index, port, result)) is not None]


def _summarize_inputs(base_raw, candidate_raw):
    """Diff declared inputs; semantic interpretation is done by the attribution logic."""
    changes = []
    base_ports = {port['id']: port for port in base_raw.get('ports', [])}
    cand_ports = {port['id']: port for port in candidate_raw.get('ports', [])}
    for port_id in sorted(base_ports.keys() | cand_ports.keys()):
        old, new = base_ports.get(port_id), cand_ports.get(port_id)
        if old is None:
            changes.append({'kind': 'port-added', 'port': port_id})
            continue
        if new is None:
            changes.append({'kind': 'port-removed', 'port': port_id})
            continue
        for field in ('propagation', 'rate_mbps'):
            if old.get(field) != new.get(field):
                changes.append({'kind': field, 'port': port_id,
                                'base': old.get(field), 'candidate': new.get(field)})
        if old.get('gate') != new.get('gate'):
            changes.append({'kind': 'gate', 'port': port_id})
        if old.get('queues') != new.get('queues'):
            changes.append({'kind': 'capacity', 'port': port_id})
    base_streams = {stream['id']: stream for stream in base_raw.get('streams', [])}
    cand_streams = {stream['id']: stream for stream in candidate_raw.get('streams', [])}
    for stream_id in sorted(base_streams.keys() | cand_streams.keys()):
        old, new = base_streams.get(stream_id), cand_streams.get(stream_id)
        if old is None:
            changes.append({'kind': 'stream-added', 'stream': stream_id})
            continue
        if new is None:
            changes.append({'kind': 'stream-removed', 'stream': stream_id})
            continue
        if old.get('path') != new.get('path'):
            changes.append({'kind': 'path', 'stream': stream_id,
                            'base': old.get('path'), 'candidate': new.get('path')})
        if old.get('deadline') != new.get('deadline'):
            changes.append({'kind': 'deadline', 'stream': stream_id,
                            'base': old.get('deadline'), 'candidate': new.get('deadline')})
        if old.get('releases') != new.get('releases'):
            changes.append({'kind': 'release', 'stream': stream_id})
        if old.get('bytes') != new.get('bytes'):
            changes.append({'kind': 'bytes', 'stream': stream_id})
        if old.get('class') != new.get('class'):
            changes.append({'kind': 'class', 'stream': stream_id})
    return changes


def _propagation_lineage(result, identity, upstream_port, downstream_port, frame_row):
    """Send -> propagation -> enqueue evidence linking two adjacent hops of one frame."""
    up_hop = frame_row['path'].index(upstream_port) + 1
    down_hop = up_hop + 1
    send = next((event for event in result['events']
                 if event['frame'] == identity and event['port'] == upstream_port
                 and event['kind'] == 'send'), None)
    enqueue = next((event for event in result['events']
                    if event['frame'] == identity and event['port'] == downstream_port
                    and event['kind'] == 'enqueue'), None)
    if send is None:
        return None
    return {'frame': identity, 'upstream_port': upstream_port, 'send_end': send['end'],
            'scheduled_arrival': send['arrival'], 'downstream_port': downstream_port,
            'enqueue_at': enqueue['at'] if enqueue is not None else None,
            'propagation': send['arrival'] - send['end'],
            'enqueue_observed': enqueue is not None}


def _missing_beyond_horizon(result, frame_row):
    """Facts the frame still owes beyond the horizon; never treated as observed."""
    missing = []
    horizon = result['horizon']
    identity = frame_row['id']
    delivered = any(event['kind'] == 'delivered' for event in result['events']
                    if event['frame'] == identity)
    if delivered:
        return missing
    last_send = next((event for event in reversed(result['events'])
                      if event['frame'] == identity and event['kind'] == 'send'), None)
    if last_send is not None and last_send['arrival'] > horizon:
        missing.append({'kind': 'arrival-beyond-horizon', 'frame': identity,
                        'port': last_send['port'], 'scheduled_at': last_send['arrival'],
                        'horizon': horizon})
    observed_ports = {event['port'] for event in result['events']
                      if event['frame'] == identity and event['port'] is not None}
    for hop_index, port in enumerate(frame_row['path'], start=1):
        if port not in observed_ports:
            missing.append({'kind': 'hop-not-observed', 'frame': identity,
                            'hop': hop_index, 'port': port, 'horizon': horizon})
    return missing


def _watch_beyond_horizon(result, target_ports):
    """Frames whose next fact on a shared egress falls after the replay cutoff.

    Two shapes are reported, always as pending observations rather than evidence
    already seen:

    * ``in-flight`` — an upstream send scheduled an arrival after the horizon, so
      the downstream enqueue was never journaled;
    * ``awaiting-arbitration`` — the frame already enqueued on the shared egress but
      no send started before the horizon, so its contention outcome is still open.

    These name exactly the segment an on-call engineer must keep reading before any
    rival explanation can be ruled out.
    """
    horizon = result['horizon']
    watch = []
    seen = set()
    for event in result['events']:
        if event['port'] not in target_ports:
            continue
        if event['kind'] == 'send' and event['arrival'] > horizon:
            key = (event['frame'], event['port'], 'in-flight')
            if key not in seen:
                seen.add(key)
                watch.append({'kind': 'watch-beyond-horizon', 'frame': event['frame'],
                              'shape': 'in-flight', 'upstream_port': event['port'],
                              'send_end': event['end'], 'scheduled_arrival': event['arrival'],
                              'horizon': horizon, 'enqueue_observed': False})
        if event['kind'] == 'enqueue':
            send = next((item for item in result['events']
                         if item['frame'] == event['frame'] and item['port'] == event['port']
                         and item['kind'] == 'send' and item['at'] >= event['at']), None)
            if send is None:
                key = (event['frame'], event['port'], 'awaiting-arbitration')
                if key not in seen:
                    seen.add(key)
                    watch.append({'kind': 'watch-beyond-horizon', 'frame': event['frame'],
                                  'shape': 'awaiting-arbitration', 'egress_port': event['port'],
                                  'enqueue_at': event['at'], 'queued_bytes': event['queued_bytes'],
                                  'gate_earliest': event.get('gate_earliest'),
                                  'horizon': horizon, 'enqueue_observed': True})
    return watch


def _chain_for_rival(result, rival_identity, changes):
    """Trace a rival's per-hop lineage and the input changes that touch it."""
    frame_row = next(row for row in result['frames'] if row['id'] == rival_identity)
    stream_id = rival_identity.rsplit(':', 1)[0]
    roots = [change for change in changes
             if change.get('stream') == stream_id or change.get('port') in frame_row['path']]
    lineage = []
    for hop_index, port in enumerate(frame_row['path'], start=1):
        event = next((item for item in result['events']
                      if item['frame'] == rival_identity and item['port'] == port
                      and item['kind'] in ('enqueue', 'send', 'drop')), None)
        if event is None:
            continue
        record = {'hop': hop_index, 'port': port, 'at': event['at'], 'kind': event['kind']}
        if event['kind'] == 'send':
            record.update(end=event['end'], arrival=event['arrival'])
        lineage.append(record)
    return {'rival': rival_identity, 'path': frame_row['path'], 'roots': roots,
            'lineage': lineage}


def _earliest_shared_divergence(base_hops, candidate_hops):
    base_by_port = {hop['port']: hop for hop in base_hops}
    cand_by_port = {hop['port']: hop for hop in candidate_hops}
    for port in base_by_port:
        old, new = base_by_port.get(port), cand_by_port.get(port)
        if old is None or new is None:
            continue
        if any(old.get(field) != new.get(field) for field in _TIMING_FIELDS):
            return port, old, new
    return None, None, None


def _rival_order_changed(base_hops, cand_hops):
    base_by_port = {hop['port']: hop for hop in base_hops}
    cand_by_port = {hop['port']: hop for hop in cand_hops}
    for port, old in base_by_port.items():
        new = cand_by_port.get(port)
        if new is None:
            return True
        if [rival['frame'] for rival in old['rivals']] != \
                [rival['frame'] for rival in new['rivals']]:
            return True
    return False


def _classify_non_contention(identity, base_row, cand_row, base_hops, cand_hops, changes,
                             candidates):
    """Pure path/deadline/propagation shifts without arbitration change get no rivalry cause."""
    stream_id = identity.rsplit(':', 1)[0]
    stream_changes = [change for change in changes if change.get('stream') == stream_id]
    if base_row['path'] != cand_row['path']:
        return 'path-only'
    # A rival whose own input changed and whose ordering moved is a genuine contention.
    if any(candidate['viable'] for candidate in candidates):
        return None
    order_changed = _rival_order_changed(base_hops, cand_hops)
    if order_changed:
        return None
    if (base_row['deadline'] != cand_row['deadline']
            and any(change['kind'] == 'deadline' for change in stream_changes)):
        return 'deadline-only'
    moved_ports = {change.get('port') for change in changes if change['kind'] == 'propagation'}
    if moved_ports:
        return 'propagation-only'
    return None


def _predecessor_send(result, target_identity, port):
    """The rival whose egress service immediately preceded the target's send.

    In a non-preemptive store-and-forward egress this predecessor is the frame that
    occupied the slot the target was waiting for.  ``None`` means the target was the
    first send on that egress (it won the arbitration rather than being blocked).
    """
    target_send = next((event for event in result['events']
                        if event['frame'] == target_identity and event['port'] == port
                        and event['kind'] == 'send'), None)
    if target_send is None:
        return None
    predecessor = None
    for event in result['events']:
        if event['kind'] != 'send' or event['port'] != port or event['frame'] == target_identity:
            continue
        if event['at'] <= target_send['at'] and event['end'] > target_send['at']:
            predecessor = event
        elif event['end'] <= target_send['at']:
            if predecessor is None or event['at'] >= predecessor['at']:
                predecessor = event
    return predecessor['frame'] if predecessor is not None else None


def _send_order(result, port):
    """Frames in the order they started transmitting on an egress."""
    return [event['frame'] for event in result['events']
            if event['kind'] == 'send' and event['port'] == port]


def _build_candidates(identity, base_result, candidate_result, old_hop, new_hop,
                      divergence_port, changes):
    candidates = []
    old_names = {rival['frame'] for rival in old_hop['rivals']}
    candidate_frames = _frame_map(candidate_result)
    target_send_observed = new_hop.get('send_at') is not None
    base_order = _send_order(base_result, divergence_port)
    cand_order = _send_order(candidate_result, divergence_port)
    predecessor = _predecessor_send(candidate_result, identity, divergence_port)
    seen = set()
    for rival in new_hop['rivals']:
        rival_identity = rival['frame']
        if rival_identity in seen:
            continue
        seen.add(rival_identity)
        chain = _chain_for_rival(candidate_result, rival_identity, changes)
        base_chain = _chain_for_rival(base_result, rival_identity, changes) \
            if rival_identity in old_names else None
        frame_row = candidate_frames[rival_identity]
        lineage_evidence = [
            evidence for upstream, downstream in zip(frame_row['path'], frame_row['path'][1:])
            if (evidence := _propagation_lineage(candidate_result, rival_identity, upstream,
                                                 downstream, frame_row)) is not None]
        root_kinds = {root['kind'] for root in chain['roots']}
        # Only a rival whose own declared inputs changed can carry a causal
        # attribution; rivals whose ordering merely moved as a downstream consequence
        # stay visible as context but are not independently attributable causes.
        causal_input_changed = bool(root_kinds) or rival_identity not in old_names
        missing = []
        for event in candidate_result['events']:
            if event['frame'] != rival_identity or event['kind'] != 'send':
                continue
            if event['arrival'] > candidate_result['horizon']:
                missing.append({'kind': 'enqueue-beyond-horizon', 'frame': rival_identity,
                                'upstream_port': event['port'],
                                'scheduled_at': event['arrival'],
                                'horizon': candidate_result['horizon']})
        reordered = (rival_identity in base_order and rival_identity in cand_order
                     and base_order.index(rival_identity) != cand_order.index(rival_identity)
                     and identity in base_order and identity in cand_order)
        if not target_send_observed:
            # The target's arbitration is beyond the cutoff: every input-changed rival
            # still in the backlog stays viable; the deciding send order is missing.
            consistent, ruling = True, 'blocker-beyond-horizon'
        elif predecessor == rival_identity:
            consistent, ruling = True, 'observed-blocker'
        elif reordered:
            consistent, ruling = True, 'observed-order-flip'
        elif predecessor is None:
            # The target won the first send.  The rival it overtook is the one ahead of
            # it in the base run but behind it in the candidate run.
            base_ahead = (identity in base_order and rival_identity in base_order
                          and base_order.index(rival_identity) < base_order.index(identity))
            cand_behind = (identity in cand_order and rival_identity in cand_order
                           and cand_order.index(rival_identity) > cand_order.index(identity))
            overtook = base_ahead and cand_behind
            consistent, ruling = overtook, ('observed-overtaken-rival' if overtook
                                             else 'ruled-out-by-arbitration-order')
        else:
            consistent, ruling = False, 'ruled-out-by-arbitration-order'
        viable = causal_input_changed and consistent
        candidates.append({
            'rival': rival_identity,
            'egress_port': divergence_port,
            'primary_kind': ('propagation' if 'propagation' in root_kinds
                             else next(iter(root_kinds), 'contention')),
            'viable': viable,
            'ruling': ruling,
            'input_changed': causal_input_changed,
            'observed_blocker': predecessor == rival_identity if target_send_observed else None,
            'shared_fact': {
                'base_present': rival_identity in old_names,
                'base_enqueue_at': _rival_enqueue(base_result, rival_identity, divergence_port),
                'candidate_enqueue_at': _rival_enqueue(candidate_result, rival_identity,
                                                       divergence_port),
            },
            'rival_chain': chain,
            'base_rival_chain': base_chain,
            'propagation_lineage': lineage_evidence,
            'decisive_moments': {
                'base_target_enqueue_at': old_hop['enqueue_at'],
                'candidate_target_enqueue_at': new_hop['enqueue_at'],
                'base_target_send_at': old_hop.get('send_at'),
                'candidate_target_send_at': new_hop.get('send_at'),
                'base_gate_earliest': old_hop.get('gate_earliest'),
                'candidate_gate_earliest': new_hop.get('gate_earliest'),
            },
            'missing_facts': missing,
        })
    return candidates


def _rival_enqueue(result, rival_identity, port):
    event = next((item for item in result['events']
                  if item['frame'] == rival_identity and item['port'] == port
                  and item['kind'] == 'enqueue'), None)
    return event['at'] if event else None


def _frame_brief(row):
    if row is None:
        return None
    return {'release': row['release'], 'deadline': row['deadline'], 'arrival': row['arrival'],
            'slack': row['slack'], 'status': row['status']}


def _self_timing_classification(changes, base_row, cand_row):
    """Classify a frame whose own path timing changed without any rival input change."""
    own_ports = set(base_row['path']) | set(cand_row['path'])
    own_changes = [change for change in changes if change.get('port') in own_ports]
    if any(change['kind'] == 'propagation' for change in own_changes):
        return 'propagation-only'
    if any(change['kind'] == 'gate' for change in own_changes):
        return 'gate'
    if any(change['kind'] == 'capacity' for change in own_changes):
        return 'capacity'
    if any(change['kind'] == 'rate_mbps' for change in own_changes):
        return 'rate'
    if any(change['kind'] == 'release' for change in changes):
        return 'release'
    return 'undetermined'


def attribute_contention(base_result, candidate_result, identity, base_raw, candidate_raw):
    """Return the evidence-backed attribution report for one frame across two runs."""
    base_frames, cand_frames = _frame_map(base_result), _frame_map(candidate_result)
    if identity not in base_frames and identity not in cand_frames:
        raise InputError('未找到该帧')
    base_row, cand_row = base_frames.get(identity), cand_frames.get(identity)
    changes = _summarize_inputs(base_raw, candidate_raw)

    if base_row is None or cand_row is None:
        return _absent_report(identity, base_row, cand_row, base_result, candidate_result, changes)

    base_hops = _hop_chains(base_result, base_row)
    cand_hops = _hop_chains(candidate_result, cand_row)
    divergence_port, old_hop, new_hop = _earliest_shared_divergence(base_hops, cand_hops)
    if divergence_port is None and not changes and base_row == cand_row:
        return {
            'frame': identity,
            'classification': 'unchanged',
            'classification_label': CLASSES['unchanged'],
            'input_changes': changes,
            'deadline_outcome': {'frame': identity, 'base': _frame_brief(base_row),
                                 'candidate': _frame_brief(cand_row), 'slack_delta': 0},
            'hops': {'base': base_hops, 'candidate': cand_hops},
            'divergence_port': None,
            'candidates': [],
            'missing_facts': [],
            'watch_beyond_horizon': [],
            'resolved': True,
            'horizons': {'base': base_result['horizon'], 'candidate': candidate_result['horizon']},
        }
    candidates = (_build_candidates(identity, base_result, candidate_result, old_hop, new_hop,
                                    divergence_port, changes)
                  if divergence_port is not None else [])
    non_contention = _classify_non_contention(identity, base_row, cand_row, base_hops,
                                              cand_hops, changes, candidates)
    deadline_outcome = {
        'frame': identity,
        'base': _frame_brief(base_row),
        'candidate': _frame_brief(cand_row),
        'slack_delta': (cand_row['slack'] - base_row['slack']
                        if base_row['slack'] is not None and cand_row['slack'] is not None else None),
    }
    missing = (_missing_beyond_horizon(base_result, base_row)
               + _missing_beyond_horizon(candidate_result, cand_row))
    target_ports = set(base_row['path']) | set(cand_row['path'])
    rival_names = {candidate['rival'] for candidate in candidates}
    watch = [item for item in
             (_watch_beyond_horizon(candidate_result, target_ports)
              + _watch_beyond_horizon(base_result, target_ports))
             if item['frame'] in rival_names]
    # Drop duplicates produced when both runs schedule the same pending arrival.
    deduped_watch = { (item['frame'], item['shape'], item['horizon'],
                      item.get('upstream_port'), item.get('egress_port')): item
                     for item in watch }
    watch = list(deduped_watch.values())
    viable = [candidate for candidate in candidates if candidate['viable']]
    if non_contention is not None:
        classification = non_contention
    elif missing and not viable:
        classification = 'undetermined'
    elif viable:
        # One or more rivals carry a real input change.  The observable mechanism is
        # always an arbitration reorder; the input kind is kept on each candidate.
        classification = 'contention'
    else:
        # No rival carries an input change: the frame's own timing moved without a
        # re-attributable contention, e.g. a pure propagation drift on its own path.
        classification = _self_timing_classification(changes, base_row, cand_row)
    resolved = (not missing and not watch and classification != 'undetermined'
                and len(viable) <= 1)
    return {
        'frame': identity,
        'classification': classification,
        'classification_label': CLASSES.get(classification, classification),
        'input_changes': changes,
        'deadline_outcome': deadline_outcome,
        'hops': {'base': base_hops, 'candidate': cand_hops},
        'divergence_port': divergence_port,
        'candidates': candidates,
        'missing_facts': missing,
        'watch_beyond_horizon': watch,
        'resolved': resolved,
        'horizons': {'base': base_result['horizon'], 'candidate': candidate_result['horizon']},
    }


def _absent_report(identity, base_row, cand_row, base_result, candidate_result, changes):
    present = base_row if base_row is not None else cand_row
    side = 'base' if base_row is not None else 'candidate'
    hops = _hop_chains(base_result if base_row is not None else candidate_result, present)
    return {
        'frame': identity,
        'classification': 'frame-absent',
        'classification_label': CLASSES['frame-absent'],
        'input_changes': changes,
        'deadline_outcome': {'frame': identity, 'base': _frame_brief(base_row),
                             'candidate': _frame_brief(cand_row), 'slack_delta': None},
        'hops': {'base': hops if side == 'base' else [],
                 'candidate': hops if side == 'candidate' else []},
        'divergence_port': None,
        'candidates': [],
        'missing_facts': [{'kind': 'frame-missing-on-one-side', 'frame': identity,
                           'missing_on': 'candidate' if side == 'base' else 'base'}],
        'watch_beyond_horizon': [],
        'resolved': False,
        'horizons': {'base': base_result['horizon'], 'candidate': candidate_result['horizon']},
    }


def changed_frames(base_result, candidate_result):
    """Frames whose stored outcome rows differ, in the same ordering as the desk table."""
    base, candidate = _frame_map(base_result), _frame_map(candidate_result)
    return [identity for identity in
            sorted(base.keys() | candidate.keys(),
                   key=lambda name: (name.split(':')[0], int(name.split(':')[1])))
            if base.get(identity) != candidate.get(identity)]
