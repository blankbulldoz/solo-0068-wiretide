"""Classify terminal or horizon-limited frames and retain deadline slack."""
from collections import Counter


def outcomes(scenario, events, receivers):
    first_delivery = {}
    last_terminal = {}
    for event in events:
        kind = event['kind']
        if kind == 'delivered':
            last_terminal[event['frame']] = event
            if event['frame'] not in first_delivery:
                first_delivery[event['frame']] = event
        elif kind == 'rejected':
            last_terminal.setdefault(event['frame'], event)
        elif kind == 'drop':
            last_terminal[event['frame']] = event
    warnings = [warning for receiver in receivers.values() for warning in receiver.warnings]
    frames = []
    for frame in scenario.frames:
        stream = frame.stream
        delivered = first_delivery.get(frame.id)
        final = last_terminal.get(frame.id)
        if delivered is not None:
            arrival = delivered['at']
        else:
            arrival = None
        slack = frame.deadline - arrival if arrival is not None else None
        if slack is not None:
            state = 'on-time' if slack >= 0 else 'late'
        elif final is not None and final['kind'] == 'drop':
            state = 'dropped'
        else:
            state = 'pending-expired' if scenario.horizon >= frame.deadline else 'pending'
        row = {'id': frame.id, 'release': frame.release, 'deadline': frame.deadline,
               'arrival': arrival, 'slack': slack, 'status': state,
               'class': stream.traffic_class, 'path': [port.id for port in stream.path]}
        if stream.protection is not None:
            row['protected'] = True
            row['copies'] = {'a': [port.id for port in stream.path],
                             'b': [port.id for port in stream.protection.redundant_path]}
            row['redundant_path'] = row['copies']['b']
        frames.append(row)
    return frames, dict(Counter(row['status'] for row in frames)), warnings
