"""Provide per-hop waiting and location evidence from a real event sequence."""
from wiretide.contracts import InputError


def frame_trace(result, identity):
    frame = next((row for row in result['frames'] if row['id'] == identity), None)
    if frame is None:
        raise InputError('未找到该帧')
    events = [row for row in result['events'] if row['frame'] == identity]
    hops = {}
    for event in events:
        if event['port'] is None:
            continue
        hop = hops.setdefault(event['hop'], {'hop': event['hop'], 'port': event['port'],
                                             'wait': None, 'state': 'queued', 'segments': []})
        if event['kind'] == 'enqueue':
            hop['enqueue'] = event['at']
        elif event['kind'] == 'send':
            segment = {'start': event['at'], 'end': event['end'], 'window': event['window']}
            if 'fragment' in event:
                segment.update(event['fragment'])
            else:
                segment.update(index=1, offset=0, payload=frame['octets'], overhead=0, final=True)
            hop['segments'].append(segment)
            if hop['wait'] is None:
                hop['wait'] = event['at'] - hop['enqueue']
            hop.update(state='sent', start=hop['segments'][0]['start'], end=event['end'])
            if 'arrival' in event:
                hop['next_arrival'] = event['arrival']
        elif event['kind'] == 'preempt':
            hop.setdefault('preemptions', []).append(
                {'at': event['at'], 'by': event['by'], 'cut_end': event['cut_end']})
        elif event['kind'] == 'preempt-denied':
            hop['preempt_denied'] = {'at': event['at'], 'reason': event['reason'],
                                     'blocked_by': event['blocked_by'],
                                     'remaining': event['remaining']}
        else:
            hop.update(state='dropped', dropped_at=event['at'])
    return {'frame': frame, 'hops': list(hops.values()), 'events': events}
