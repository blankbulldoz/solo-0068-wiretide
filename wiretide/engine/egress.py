"""Combine each queue head's gate qualification with link occupancy and credit."""
from wiretide.gates.clock import Clock
from wiretide.gates.eligibility import eligibility

from .backlog import Backlog
from .credit import CreditMeter


class Egress:
    def __init__(self, port, journal=None):
        self.port = port
        self.clock = Clock(port.table)
        self.free_at = 0
        self.queues = {kind: Backlog(port.queue_bytes[kind])
                       for kind in sorted(port.queue_bytes, reverse=True)}
        self.journal = journal
        self.meters = {kind: CreditMeter(port.id, kind, config,
                                         sink=journal.record_credit if journal else None)
                       for kind, config in port.credit.items()}
        # (class, start, end, frame_id) of the one non-preemptive serialization
        self.active = None
        self._send_credit_before = {}

    # -- credit lifecycle driven by the replay batch loop -------------------

    def pump(self, time):
        """Advance every meter to ``time`` and close a finished send."""
        for meter in self.meters.values():
            meter.advance(self.clock, time)
        if self.active is not None and time >= self.active[2]:
            self._finalize_send(time)

    def note_arrival(self, kind, time):
        """Sync credit before an enqueue changes the queue's waiting role."""
        meter = self.meters.get(kind)
        if meter is None:
            return
        meter.advance(self.clock, time)
        if self.active is not None and self.active[0] == kind:
            # This queue's frame is serializing: the meter stays in send mode.
            return
        if meter.mode != 'wait':
            # Transition idle -> waiting; an already-waiting meter keeps its
            # active pause interval and the advance above owns boundary events.
            meter.become_wait(time, self.clock)

    def begin_send(self, kind, time, duration, frame_id):
        meter = self.meters.get(kind)
        credit_before = meter.credit if meter is not None else None
        if meter is not None:
            self._send_credit_before[kind] = credit_before
            meter.begin_send(time)
        self.active = (kind, time, time + duration, frame_id)
        return credit_before

    def _finalize_send(self, time):
        kind, start, end, frame_id = self.active
        meter = self.meters.get(kind)
        if meter is not None:
            config = meter.cfg
            meter.emit({'at': end, 'phase': 'debit-complete', 'frame_id': frame_id,
                        'credit_before': self._send_credit_before.get(kind),
                        'credit_after': meter.credit,
                        'debit_rate': config.debit, 'duration': end - start,
                        'clamped': meter.credit == config.lower})
            if self.queues[kind].head() is not None:
                meter.become_wait(end, self.clock)
            else:
                meter.become_idle(end, self.clock)
            self._send_credit_before.pop(kind, None)
        self.active = None

    # -- arbitration --------------------------------------------------------

    def _head_start(self, kind, queue, time):
        """Return ``(earliest_start, duration, window, immediate)`` for a head.

        ``earliest_start`` is the first instant at which gate fit, credit
        non-negativity and (caller-checked) line idleness all hold.  ``None``
        means this head can never start under the configured table/credit.
        """
        frame, _ = queue.head()
        duration = self.port.duration(frame.stream.octets)
        gate = eligibility(self.clock, time, kind, duration)
        if gate.earliest is None:
            return None, duration, gate.window, False
        meter = self.meters.get(kind)
        if meter is None:
            immediate = gate.earliest == time
            return gate.earliest, duration, gate.window, immediate
        credit_ready = meter.earliest_nonnegative(self.clock, time)
        if credit_ready is None:
            return None, duration, gate.window, False
        candidate = max(gate.earliest, credit_ready)
        refit = eligibility(self.clock, candidate, kind, duration)
        if refit.earliest != candidate:
            candidate = refit.earliest
            if candidate is None:
                return None, duration, gate.window, False
        immediate = candidate == time
        window = gate.window if immediate else refit.window
        return candidate, duration, window, immediate

    def next_send(self, time):
        if self.free_at > time:
            return self.free_at, None
        future = None
        for kind, queue in self.queues.items():
            if queue.head() is None:
                continue
            start, duration, window, immediate = self._head_start(kind, queue, time)
            if start is None:
                continue
            if immediate:
                return None, (queue, duration, window, kind)
            if future is None or start < future:
                future = start
        return future, None
