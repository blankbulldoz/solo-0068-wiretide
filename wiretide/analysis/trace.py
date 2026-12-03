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
                                             'wait': None, 'state': 'queued'})
        if event['kind'] == 'enqueue':
            hop['enqueue'] = event['at']
        elif event['kind'] == 'send':
            hop.update(wait=event['at'] - hop['enqueue'], state='sent',
                       start=event['at'], end=event['end'], next_arrival=event['arrival'])
        else:
            hop.update(state='dropped', dropped_at=event['at'])
    return {'frame': frame, 'hops': list(hops.values()), 'events': events}
