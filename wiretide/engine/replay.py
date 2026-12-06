"""Advance a deterministic store-and-forward transmission replay."""
from wiretide.gates.eligibility import eligibility

from .agenda import Agenda
from .egress import Egress
from .journal import Journal, span_data, window_data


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
        gate = eligibility(egress.clock, stamp, frame.stream.traffic_class, port.duration(frame.stream.octets))
        self.journal.record('enqueue', stamp, frame, hop, queued_bytes=queue.used,
                            prior_bytes=before, line_free_at=max(stamp, egress.free_at),
                            gate_reason=gate.reason, gate_earliest=gate.earliest,
                            gate_mode=gate.mode, gate_span=span_data(gate.span))
        return port.id

    def _start_eligible(self, port, stamp):
        egress = self.egresses[port]
        next_time, choice = egress.next_send(stamp)
        if choice is None:
            self.agenda.wake(port, next_time)
            return
        queue, duration, permit = choice
        frame, hop = queue.begin()
        egress.free_at = stamp + duration
        arrival = egress.free_at + egress.port.propagation
        self.journal.record('send', stamp, frame, hop, end=egress.free_at, arrival=arrival,
                            window=window_data(permit.window), gate_mode=permit.mode,
                            gate_span=span_data(permit.span), queued_bytes=queue.used)
        self.agenda.arrive(arrival, frame, hop + 1)
        self.agenda.wake(port, egress.free_at)

    def run(self):
        for stamp, arrivals, ready in self.agenda.batches(self.scenario.horizon):
            for frame, hop in arrivals:
                port = self._receive(stamp, frame, hop)
                if port is not None:
                    ready.add(port)
            if stamp < self.scenario.horizon:
                for port in sorted(ready):
                    self._start_eligible(port, stamp)
        return self.journal.events
