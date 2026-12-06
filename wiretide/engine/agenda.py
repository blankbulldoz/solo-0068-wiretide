"""Groups same-time arrivals and coalesces outstanding wakeups per egress."""
from collections import defaultdict
from heapq import heappop, heappush


class Agenda:
    def __init__(self):
        self.pending = []
        self.arrivals = defaultdict(list)
        self.due_ports = defaultdict(set)
        self.switch_ports = defaultdict(list)
        self.wake_at = {}
        self.times = set()

    def _schedule(self, stamp):
        if stamp not in self.times:
            heappush(self.pending, stamp)
            self.times.add(stamp)

    def arrive(self, stamp, frame, hop):
        self.arrivals[stamp].append((frame, hop))
        self._schedule(stamp)

    def notice(self, port, stamp):
        """Schedule a one-off gate switch notice for an egress."""
        self.switch_ports[stamp].append(port)
        self._schedule(stamp)

    def wake(self, port, stamp):
        if self.wake_at.get(port) == stamp:
            return
        if port in self.wake_at:
            self.due_ports[self.wake_at[port]].discard(port)
        if stamp is None:
            self.wake_at.pop(port, None)
            return
        self.wake_at[port] = stamp
        self.due_ports[stamp].add(port)
        self._schedule(stamp)

    def batches(self, horizon):
        while self.pending and self.pending[0] <= horizon:
            stamp = heappop(self.pending)
            self.times.remove(stamp)
            arrivals = sorted(self.arrivals.pop(stamp, []), key=lambda item: item[0].ordering)
            ready = self.due_ports.pop(stamp, set())
            switches = sorted(self.switch_ports.pop(stamp, []))
            for port in ready:
                self.wake_at.pop(port)
            yield stamp, arrivals, ready, switches
