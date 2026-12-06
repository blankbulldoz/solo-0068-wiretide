"""Advance a deterministic store-and-forward transmission replay."""
from wiretide.gates.eligibility import eligibility

from .agenda import Agenda
from .egress import Egress
from .journal import Journal, window_data
from .receiver import Receiver


class Replay:
    def __init__(self, scenario):
        self.scenario = scenario
        self.agenda = Agenda()
        self.egresses = {name: Egress(port) for name, port in scenario.ports.items()}
        self.journal = Journal()
        self.receivers = {stream.id: Receiver(stream)
                          for stream in scenario.streams.values() if stream.protection is not None}
        for unit in scenario.units:
            self.agenda.arrive(unit.release, unit, 0)

    def _at_sink(self, stamp, arrivals):
        by_stream = {}
        for unit in arrivals:
            by_stream.setdefault(unit.stream.id, []).append(unit)
        for stream_id, units in by_stream.items():
            receiver = self.receivers.get(stream_id)
            if receiver is None:
                for unit in units:
                    self.journal.record('delivered', stamp, unit, len(unit.path))
                continue
            for detail in receiver.decide_batch(units, stamp):
                unit = next(item for item in units if item.id == detail['copy'])
                kind = 'delivered' if detail['accepted'] else 'rejected'
                self.journal.record_sink(kind, stamp, unit, detail)

    def _receive(self, stamp, unit, hop):
        port = unit.path[hop]
        egress = self.egresses[port.id]
        queue = egress.queues[unit.stream.traffic_class]
        before = queue.used
        if not queue.offer(unit, hop):
            self.journal.record('drop', stamp, unit, hop, queued_bytes=before,
                                capacity=queue.capacity, octets=unit.stream.octets)
            return None
        gate = eligibility(egress.clock, stamp, unit.stream.traffic_class, port.duration(unit.stream.octets))
        self.journal.record('enqueue', stamp, unit, hop, queued_bytes=queue.used,
                            prior_bytes=before, line_free_at=max(stamp, egress.free_at),
                            gate_reason=gate.reason, gate_earliest=gate.earliest)
        return port.id

    def _start_eligible(self, port, stamp):
        egress = self.egresses[port]
        next_time, choice = egress.next_send(stamp)
        if choice is None:
            self.agenda.wake(port, next_time)
            return
        queue, duration, window = choice
        unit, hop = queue.begin()
        egress.free_at = stamp + duration
        arrival = egress.free_at + egress.port.propagation
        self.journal.record('send', stamp, unit, hop, end=egress.free_at, arrival=arrival,
                            window=window_data(window), queued_bytes=queue.used)
        self.agenda.arrive(arrival, unit, hop + 1)
        self.agenda.wake(port, egress.free_at)

    def run(self):
        for stamp, arrivals, ready in self.agenda.batches(self.scenario.horizon):
            sink_arrivals = []
            for unit, hop in arrivals:
                if hop == len(unit.path):
                    sink_arrivals.append(unit)
                    continue
                port = self._receive(stamp, unit, hop)
                if port is not None:
                    ready.add(port)
            if sink_arrivals:
                self._at_sink(stamp, sink_arrivals)
            if stamp < self.scenario.horizon:
                for port in sorted(ready):
                    self._start_eligible(port, stamp)
        return self.journal.events
