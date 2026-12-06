"""Classify terminal or horizon-limited frames and retain deadline slack."""
from collections import Counter


def outcomes(scenario, events):
    last_event = {event['frame']: event for event in events}
    frames = []
    for frame in scenario.frames:
        final = last_event[frame.id]
        arrival = final['at'] if final['kind'] == 'delivered' else None
        slack = frame.deadline - arrival if arrival is not None else None
        if slack is not None:
            state = 'on-time' if slack >= 0 else 'late'
        elif final['kind'] == 'drop':
            state = 'dropped'
        else:
            state = 'pending-expired' if scenario.horizon >= frame.deadline else 'pending'
        frames.append({'id': frame.id, 'release': frame.release, 'deadline': frame.deadline,
                       'arrival': arrival, 'slack': slack, 'status': state,
                       'class': frame.stream.traffic_class, 'octets': frame.stream.octets,
                       'path': [port.id for port in frame.stream.path]})
    return frames, dict(Counter(row['status'] for row in frames))
