"""Record actual state transitions and the window that authorized a start."""
def window_data(window):
    return {'cycle': window.cycle, 'slot': window.index, 'start': window.start,
            'end': window.end, 'usable_until': window.usable_until, 'open': sorted(window.slot.classes)}


class Journal:
    def __init__(self):
        self.events = []

    def record(self, kind, stamp, frame, hop, **fields):
        port = frame.stream.path[hop].id if hop < len(frame.stream.path) else None
        self.events.append({'kind': kind, 'at': stamp, 'frame': frame.id,
                            'hop': hop + 1 if port else None, 'port': port,
                            'class': frame.stream.traffic_class, **fields})

    def record_credit(self, entry):
        """Record a queue-credit boundary without tying it to a frame id.

        Credit events are system evidence: ``frame`` stays ``None`` so frame
        outcome classification and per-frame traces never mistake them for
        delivery/drop transitions.  A referenced frame is kept as ``frame_id``.
        """
        event = {'kind': 'credit', 'at': entry['at'], 'frame': None, 'hop': None,
                 'port': entry['port'], 'class': entry['class'],
                 'credit_phase': entry['phase']}
        for key, value in entry.items():
            if key not in ('at', 'port', 'class', 'phase'):
                event[key] = value
        self.events.append(event)
