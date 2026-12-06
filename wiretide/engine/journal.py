"""Record actual state transitions and the window that authorized a start."""


def window_data(window):
    return {'cycle': window.cycle, 'slot': window.index, 'start': window.start,
            'end': window.end, 'usable_until': window.usable_until, 'open': sorted(window.slot.classes)}


class Journal:
    def __init__(self):
        self.events = []

    def record(self, kind, stamp, unit, hop, **fields):
        path = unit.path
        port = path[hop].id if hop < len(path) else None
        event = {'kind': kind, 'at': stamp, 'frame': unit.frame_id, 'hop': hop + 1 if port else None,
                 'port': port, 'class': unit.stream.traffic_class, **fields}
        if unit.stream.protection is not None:
            event['copy'] = unit.label
            event['copy_id'] = unit.id
        self.events.append(event)

    def record_sink(self, kind, stamp, unit, detail):
        event = {'kind': kind, 'at': stamp, 'frame': unit.frame_id, 'hop': None, 'port': None,
                 'class': unit.stream.traffic_class, **detail}
        if unit.stream.protection is not None:
            event['copy'] = unit.label
            event['copy_id'] = unit.id
        self.events.append(event)
