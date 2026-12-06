"""Record actual state transitions and the window that authorized a start."""
def window_data(window):
    return {'cycle': window.cycle, 'slot': window.index, 'start': window.start,
            'end': window.end, 'usable_until': window.usable_until, 'open': sorted(window.slot.classes)}


def span_data(span):
    if span is None:
        return None
    return {'mode': span.label, 'class': span.traffic_class, 'start': span.start, 'end': span.end,
            'usable_until': span.usable_until, 'guard_band': span.guard_band,
            'guard_slot': {'cycle': span.guard_slot.cycle, 'slot': span.guard_slot.index,
                           'start': span.guard_slot.start, 'end': span.guard_slot.end},
            'physical_slots': [{'cycle': item.cycle, 'slot': item.index,
                                'start': item.start, 'end': item.end} for item in span.slots]}


class Journal:
    def __init__(self):
        self.events = []

    def record(self, kind, stamp, frame, hop, **fields):
        port = frame.stream.path[hop].id if hop < len(frame.stream.path) else None
        self.events.append({'kind': kind, 'at': stamp, 'frame': frame.id,
                            'hop': hop + 1 if port else None, 'port': port,
                            'class': frame.stream.traffic_class, **fields})
