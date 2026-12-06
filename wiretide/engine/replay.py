"""Advance a deterministic store-and-forward transmission replay."""
from .agenda import Agenda
from .egress import Egress
from .journal import Journal, window_data


class Replay:
    def __init__(self, scenario):
        self.scenario = scenario
        self.agenda = Agenda()
        self.egresses = {name: Egress(port) for name, port in scenario.ports.items()}
        self.journal = Journal()
        for frame in scenario.frames:
            self.agenda.arrive(frame.release, frame, 0)

    def _receive(self, stamp, frame, hop):
        if hop == len(frame.stream.path):
            self.journal.record('delivered', stamp, frame, hop)
            return None
        port = frame.stream.path[hop]
        egress = self.egresses[port.id]
        queue = egress.queues[frame.stream.traffic_class]
        before = queue.used
        if not queue.offer(frame, hop):
            self.journal.record('drop', stamp, frame, hop, queued_bytes=before,
                                capacity=queue.capacity, octets=frame.stream.octets)
            return None
        reason, earliest = egress.explain(stamp, frame.stream.traffic_class, frame.stream.octets)
        self.journal.record('enqueue', stamp, frame, hop, queued_bytes=queue.used,
                            prior_bytes=before, line_free_at=max(stamp, egress.free_at),
                            gate_reason=reason, gate_earliest=earliest)
        decision = egress.cut(stamp)
        if decision is not None:
            if decision['type'] == 'cut':
                partial = egress.partials[egress.current['kind']]
                self.journal.record('preempt', stamp, partial['frame'], partial['hop'],
                                    by=decision['express'].id, cut_end=decision['cut_end'])
            else:
                self.journal.record('preempt-denied', stamp, decision['express'],
                                    decision['express_hop'], reason=decision['reason'],
                                    blocked_by=egress.partials[egress.current['kind']]['frame'].id,
                                    remaining=decision['remaining'])
        return port.id

    def _finish_fragment(self, egress, stamp):
        current = egress.current
        if current is None or current['end'] > stamp:
            return []
        partial = egress.partials[current['kind']]
        frame = partial['frame']
        partial['offset'] += current['payload']
        partial['fragments'] += 1
        egress.current = None
        if partial['offset'] < frame.stream.octets:
            return []
        hop = partial['hop']
        del egress.partials[current['kind']]
        arrival = current['end'] + egress.port.propagation
        if arrival <= stamp:
            return [(frame, hop + 1)]
        self.agenda.arrive(arrival, frame, hop + 1)
        return []

    def _start_eligible(self, port, stamp):
        egress = self.egresses[port]
        next_time, choice = egress.next_send(stamp)
        if choice is None:
            self.agenda.wake(port, next_time)
            return
        kind, frame, hop, offset, payload, overhead, final, window = choice
        end = stamp + egress.port.duration(payload + overhead)
        egress.free_at = end
        if egress.port.preemption is None:
            queue = egress.queues[kind]
            queue.begin()
            arrival = end + egress.port.propagation
            self.journal.record('send', stamp, frame, hop, end=end, arrival=arrival,
                                window=window_data(window), queued_bytes=queue.used)
            self.agenda.arrive(arrival, frame, hop + 1)
        else:
            if offset == 0:
                egress.queues[kind].begin()
                egress.partials[kind] = {'frame': frame, 'hop': hop, 'offset': 0, 'fragments': 0}
            partial = egress.partials[kind]
            fragment = {'index': partial['fragments'] + 1, 'offset': offset,
                        'payload': payload, 'overhead': overhead, 'final': final}
            fields = {'fragment': fragment}
            if final:
                fields['arrival'] = end + egress.port.propagation
            event = self.journal.record('send', stamp, frame, hop, end=end,
                                        window=window_data(window),
                                        queued_bytes=egress.queues[kind].used, **fields)
            egress.current = {'kind': kind, 'start': stamp, 'payload': payload,
                              'end': end, 'event': event, 'cut': False}
        self.agenda.wake(port, end)

    def run(self):
        for stamp, arrivals, ready in self.agenda.batches(self.scenario.horizon):
            arrived = []
            for port in sorted(ready):
                arrived.extend(self._finish_fragment(self.egresses[port], stamp))
            if arrived:
                arrivals = sorted([*arrivals, *arrived], key=lambda item: item[0].ordering)
            for frame, hop in arrivals:
                port = self._receive(stamp, frame, hop)
                if port is not None:
                    ready.add(port)
            if stamp < self.scenario.horizon:
                for port in sorted(ready):
                    self._start_eligible(port, stamp)
        return self.journal.events
