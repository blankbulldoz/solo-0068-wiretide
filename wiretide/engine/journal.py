"""Record actual state transitions and the window that authorized a start."""
def window_data(window):
    return {'cycle': window.cycle, 'slot': window.index, 'start': window.start,
            'end': window.end, 'usable_until': window.usable_until,
            'open': sorted(window.slot.classes), 'generation': window.generation}


class Journal:
    def __init__(self):
        self.events = []

    def record(self, kind, stamp, frame, hop, **fields):
        port = frame.stream.path[hop].id if hop < len(frame.stream.path) else None
        self.events.append({'kind': kind, 'at': stamp, 'frame': frame.id,
                            'hop': hop + 1 if port else None, 'port': port,
                            'class': frame.stream.traffic_class, **fields})

    def record_switch(self, port, stamp, planned_at, window):
        self.events.append({'kind': 'switch', 'at': stamp, 'frame': None, 'hop': None,
                            'port': port, 'class': None, 'planned_at': planned_at,
                            'window': window_data(window)})
