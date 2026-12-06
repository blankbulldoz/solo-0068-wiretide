"""Combine each queue head's gate qualification with link occupancy."""
from wiretide.gates.clock import Clock, GateTimeline
from wiretide.gates.eligibility import eligibility

from .backlog import Backlog


class Egress:
    def __init__(self, port):
        self.port = port
        self.clock = GateTimeline(port.table, port.switch) if port.switch else Clock(port.table)
        self.free_at = 0
        self.queues = {kind: Backlog(port.queue_bytes[kind]) for kind in sorted(port.queue_bytes, reverse=True)}

    def next_send(self, time):
        if self.free_at > time:
            return self.free_at, None
        future = None
        for kind, queue in self.queues.items():
            if queue.head() is None:
                continue
            frame, _ = queue.head()
            duration = self.port.duration(frame.stream.octets)
            permit = eligibility(self.clock, time, kind, duration)
            if permit.earliest == time:
                return None, (queue, duration, permit.window)
            if permit.earliest is not None and (future is None or permit.earliest < future):
                future = permit.earliest
        return future, None
