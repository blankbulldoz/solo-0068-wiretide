"""Turn replay events into admission verdicts and exit evidence.

The classification is frame-identity aligned (``stream:sequence``) and uses the
same terminal states as ``analysis.outcomes``.  Queue reconstruction replays
the journal's enqueue/send ordering per port and class so that downstream
crowding and cross-cycle queueing have concrete frame-level witnesses.
"""
from collections import defaultdict, deque

HARD_NEW_CODES = {
    'late': 'new-late',
    'dropped': 'new-drop',
    'pending-expired': 'new-expired',
}


def frame_rows(result):
    return {row['id']: row for row in result['frames']}


def events_for_frame(result, identity):
    return [event for event in result['events'] if event['frame'] == identity]


def classify_new_stream(stream, rows):
    """Return ``(hard_violations, inconclusive_ids, slacks)`` for one stream.

    ``pending`` means the frame is still unfinished at the cutoff and its
    deadline lies beyond the horizon: the fixed range cannot decide it, so it
    is reported as inconclusive rather than as a hard failure.
    """
    violations = []
    inconclusive = []
    slacks = {}
    for number in range(1, stream.count + 1):
        identity = f'{stream.id}:{number}'
        row = rows[identity]
        slacks[identity] = row['slack']
        code = HARD_NEW_CODES.get(row['status'])
        if code is not None:
            detail = {'status': row['status'], 'release': row['release'],
                      'deadline': row['deadline'], 'arrival': row['arrival'],
                      'slack': row['slack']}
            violations.append({'code': code, 'frame': identity,
                               'stream': stream.id, 'scope': 'new-stream',
                               'detail': detail})
        elif row['status'] == 'pending':
            inconclusive.append(identity)
    return violations, inconclusive, slacks


def classify_existing(base_rows, rows):
    """Guard the baseline: no new drops, no lost deliveries, no worse slack."""
    violations = []
    diffs = []
    for identity, base in base_rows.items():
        current = rows[identity]
        base_slack, current_slack = base['slack'], current['slack']
        delta = (current_slack - base_slack
                 if base_slack is not None and current_slack is not None else None)
        changed = (base['status'] != current['status']
                   or base['arrival'] != current['arrival']
                   or base_slack != current_slack)
        if changed:
            diffs.append({'frame': identity, 'base_status': base['status'],
                           'candidate_status': current['status'],
                           'base_arrival': base['arrival'],
                           'candidate_arrival': current['arrival'],
                           'base_slack': base_slack, 'candidate_slack': current_slack,
                           'slack_delta': delta})
        if base['status'] != 'dropped' and current['status'] == 'dropped':
            violations.append({
                'code': 'existing-new-drop', 'frame': identity,
                'stream': identity.split(':', 1)[0], 'scope': 'existing-stream',
                'detail': {'base_status': base['status'],
                          'candidate_status': current['status'],
                          'base_arrival': base['arrival'],
                          'candidate_arrival': current['arrival']}})
        elif base['arrival'] is not None and current['arrival'] is None:
            violations.append({
                'code': 'existing-undelivered', 'frame': identity,
                'stream': identity.split(':', 1)[0], 'scope': 'existing-stream',
                'detail': {'base_status': base['status'],
                           'candidate_status': current['status'],
                           'base_arrival': base['arrival'],
                           'candidate_status': current['status']}})
        elif (base_slack is not None and current_slack is not None
              and current_slack < base_slack):
            violations.append({
                'code': 'existing-slack-worse', 'frame': identity,
                'stream': identity.split(':', 1)[0], 'scope': 'existing-stream',
                'detail': {'base_slack': base_slack,
                           'candidate_slack': current_slack, 'slack_delta': delta,
                           'base_arrival': base['arrival'],
                           'candidate_arrival': current['arrival'],
                           'base_deadline': base['deadline'],
                           'candidate_deadline': current['deadline']}})
    return violations, diffs


def reconstruct_queues(events):
    """Replay per-port/class FIFO membership; return wait records and drops."""
    queues = defaultdict(deque)
    enqueued_at = {}
    waits = []
    drops = []
    for event in events:
        key = (event['port'], event['class']) if event.get('port') else None
        kind = event['kind']
        if kind == 'enqueue':
            queues[key].append(event['frame'])
            enqueued_at[(event['frame'], event['port'])] = event['at']
        elif kind == 'drop':
            drops.append({'at': event['at'], 'frame': event['frame'],
                          'port': event['port'], 'class': event['class'],
                          'hop': event['hop'], 'queued_bytes': event['queued_bytes'],
                          'capacity': event['capacity'], 'octets': event['octets'],
                          'occupants': list(queues[key])})
        elif kind == 'send':
            queue = queues[key]
            if queue and queue[0] == event['frame']:
                queue.popleft()
            else:  # pragma: no cover - the engine guarantees FIFO head removal
                try:
                    queue.remove(event['frame'])
                except ValueError:
                    pass
            queued_at = enqueued_at.get((event['frame'], event['port']))
            waits.append({
                'frame': event['frame'], 'port': event['port'],
                'class': event['class'], 'hop': event['hop'],
                'enqueued_at': queued_at, 'sent_at': event['at'],
                'wait_us': (event['at'] - queued_at) if queued_at is not None else None,
                'send_end': event['end'], 'next_arrival': event['arrival'],
                'window': event.get('window'),
                'queued_after': list(queue)})
    return waits, drops


def cutoff_disposition(result, horizon, new_ids):
    """Explicitly account for frames not delivered by the verification cutoff."""
    rows = frame_rows(result)
    by_frame = defaultdict(list)
    for event in result['events']:
        by_frame[event['frame']].append(event)
    in_flight, queued = [], []
    for identity, row in rows.items():
        if row['arrival'] is not None:
            continue
        events = by_frame.get(identity, [])
        if not events or events[-1]['kind'] == 'drop':
            continue
        item = {'frame': identity, 'stream': identity.split(':', 1)[0],
                'new': identity.split(':', 1)[0] in new_ids,
                'status': row['status'], 'release': row['release'],
                'deadline': row['deadline']}
        last = events[-1]
        if last['kind'] == 'send':
            phase = 'serializing-at-cutoff' if last['end'] > horizon else 'propagating-at-cutoff'
            in_flight.append({**item, 'phase': phase, 'port': last['port'],
                              'hop': last['hop'], 'sent_at': last['at'],
                              'send_end': last['end'],
                              'next_arrival': last['arrival']})
        elif last['kind'] == 'enqueue':
            queued.append({**item, 'port': last['port'], 'hop': last['hop'],
                           'enqueued_at': last['at'],
                           'queued_bytes': last.get('queued_bytes'),
                           'gate_reason': last.get('gate_reason'),
                           'gate_earliest': last.get('gate_earliest')})
    return {'horizon': horizon, 'in_flight': in_flight, 'queued': queued}


def failure_evidence(result, violation, waits, drops):
    """Collect the replayable hop evidence behind one exclusion verdict."""
    identity = violation['frame']
    frame_events = events_for_frame(result, identity)
    frame_waits = [wait for wait in waits if wait['frame'] == identity]
    frame_drops = [drop for drop in drops if drop['frame'] == identity]
    return {
        'code': violation['code'], 'frame': identity,
        'scope': violation['scope'], 'detail': violation['detail'],
        'events': frame_events,
        'queue_waits': frame_waits,
        'drop': frame_drops[0] if frame_drops else None,
    }


def contention_summary(new_ids, waits, drops, limit=12):
    """Cross-cycle queueing witnesses for the offset table."""
    records = []
    for wait in waits:
        if wait['frame'].split(':', 1)[0] not in new_ids:
            continue
        if wait['wait_us']:
            records.append({'kind': 'queue-wait', 'frame': wait['frame'],
                            'port': wait['port'], 'class': wait['class'],
                            'hop': wait['hop'], 'enqueued_at': wait['enqueued_at'],
                            'sent_at': wait['sent_at'], 'wait_us': wait['wait_us'],
                            'send_end': wait['send_end'],
                            'next_arrival': wait['next_arrival'],
                            'frames_still_queued_after': wait['queued_after']})
    for drop in drops:
        if drop['frame'].split(':', 1)[0] in new_ids:
            records.append({'kind': 'queue-drop', **drop})
    records.sort(key=lambda item: (item.get('sent_at') or item.get('at') or 0,
                                   item['frame']))
    return records[:limit]
