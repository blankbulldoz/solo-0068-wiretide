"""Optional integer credit shaping for one class queue on one egress.

The meter is a deterministic, integer-only approximation of a credit-based
shaper coupled to the periodic gate table.  All time units are microseconds
and all rates are integer credit units per microsecond.

Rules (the public engineering contract for the ``credit`` queue block):

* A queue without a ``credit`` block keeps the original gate/fit arbitration
  byte-for-byte; this module is inert for it.
* Credit starts at zero and is always clamped to ``[lower, upper]`` where
  ``lower <= 0 <= upper``.
* While the queue has a head waiting (mode ``wait``), credit grows at
  ``gain`` units per open microsecond, but only over half-open slot intervals
  whose ``open`` list contains the class.  Guard tails are part of the slot
  for credit accounting; the guard still participates solely in the
  "the whole frame fits before ``usable_until``" start test.
* While one of this queue's frames is being serialized (mode ``send``),
  credit decreases at ``debit`` units per microsecond.
* When the class gate is closed and the queue is not sending, credit is
  frozen; pause start/end boundaries are emitted for the ledger.
* An idle (empty) queue with positive credit resets to zero immediately.
  Negative credit (debt) on an idle queue recovers toward zero at ``gain``
  only while the class slot is open and is clamped at zero; it never grows
  positive while the queue is empty.
* A head may start only when credit is non-negative at the decision instant,
  the line is free and the whole frame fits an open window.

The meter never scans microsecond ticks: ``advance`` walks slot boundaries
between two agenda stamps and records the exact integer boundary values.
"""
from typing import Callable

from wiretide.fabric.credit import CreditConfig

__all__ = ['CreditMeter', 'crossing_time']


def crossing_time(clock, kind, now, credit, gain):
    """Earliest absolute instant t >= now at which credit reaches >= 0.

    ``credit`` is negative and ``gain`` positive.  Returns ``None`` when the
    class has no open slot at all.  The walk is over slot boundaries, not
    ticks, so a long idle gap costs one iteration per crossed slot.
    """
    if credit >= 0:
        return now
    if gain <= 0:
        return None
    debt = -credit
    t = now
    while True:
        window = clock.locate(t)
        segment_end = window.end
        if kind in window.slot.classes:
            open_length = segment_end - t
            needed_open = (debt + gain - 1) // gain
            if needed_open <= open_length:
                return t + needed_open
            debt -= gain * open_length
        t = segment_end


class CreditMeter:
    """Per-queue credit state plus a chronological boundary ledger."""

    def __init__(self, port_id, kind, config, sink=None):
        self.port_id = port_id
        self.kind = kind
        self.cfg = config
        self.sink: Callable[[dict], None] | None = sink
        self.credit = 0
        self.at = 0
        self.mode = 'idle'  # idle | wait | send
        self.pause_start = None
        self.entries = []

    def emit(self, entry):
        entry.setdefault('port', self.port_id)
        entry.setdefault('class', self.kind)
        self.entries.append(entry)
        if self.sink is not None:
            self.sink(entry)

    # -- mode transitions (the caller has already synced to ``now``) -------

    def become_wait(self, now, clock):
        self.mode = 'wait'
        self.at = now
        window = clock.locate(now)
        if self.kind in window.slot.classes:
            self.pause_start = None
        else:
            # Waiting starts inside a closed segment: the accumulation pause
            # begins at this same timestamp and must stay visible.
            self.pause_start = now
            self.emit({'at': now, 'phase': 'pause-start', 'reason': 'gate-closed',
                       'credit': self.credit, 'slot': window.index,
                       'window_start': window.start, 'window_end': window.end})

    def begin_send(self, now):
        self.mode = 'send'
        self.at = now
        self.pause_start = None

    def become_idle(self, now, clock):
        if self.credit > 0:
            self.emit({'at': now, 'phase': 'idle-reset', 'credit_before': self.credit,
                       'credit_after': 0, 'reason': 'idle-positive-reset'})
            self.credit = 0
        self.mode = 'idle'
        self.at = now
        window = clock.locate(now)
        self.pause_start = now if self.credit < 0 and self.kind not in window.slot.classes else None

    # -- time advancement ---------------------------------------------------

    def advance(self, clock, end):
        if end < self.at:
            raise ValueError('信用时钟不可倒退')
        if end == self.at:
            return
        if self.mode == 'send':
            self.credit = max(self.cfg.lower,
                               self.credit - self.cfg.debit * (end - self.at))
            self.at = end
            return
        if self.mode == 'idle':
            if self.credit > 0:
                self.emit({'at': self.at, 'phase': 'idle-reset',
                           'credit_before': self.credit, 'credit_after': 0,
                           'reason': 'idle-positive-reset'})
                self.credit = 0
            if self.credit < 0 and self.cfg.gain > 0:
                self._grow(clock, end, cap=0, idle=True)
            else:
                self.at = end
            return
        self._grow(clock, end, cap=self.cfg.upper, idle=False)

    def earliest_nonnegative(self, clock, now):
        return crossing_time(clock, self.kind, now, self.credit, self.cfg.gain)

    def _grow(self, clock, end, cap, idle):
        t = self.at
        while t < end:
            window = clock.locate(t)
            segment_end = min(end, window.end)
            if self.kind in window.slot.classes:
                if self.pause_start is not None:
                    self.emit({'at': t, 'phase': 'pause-end',
                               'pause_start': self.pause_start,
                               'paused_us': t - self.pause_start,
                               'credit': self.credit, 'slot': window.index,
                               'window_start': window.start, 'window_end': window.end})
                    self.pause_start = None
                self._accumulate_open(t, segment_end, window, cap, idle)
            elif self.pause_start is None:
                # A closed segment is evidence only when accumulation is actually
                # active: a waiting head, or idle debt recovering toward zero.
                # An idle queue already at credit zero has nothing to pause.
                if self.mode == 'wait' or self.credit < 0:
                    self.emit({'at': t, 'phase': 'pause-start', 'reason': 'gate-closed',
                               'credit': self.credit, 'slot': window.index,
                               'window_start': window.start, 'window_end': window.end})
                    self.pause_start = t
            t = segment_end
        self.at = end

    def _accumulate_open(self, a, b, window, cap, idle):
        gain = self.cfg.gain
        length = b - a
        if self.credit < 0 and gain > 0:
            needed = ( -self.credit + gain - 1) // gain
            if needed <= length:
                cross = a + needed
                credit_prev = self.credit + gain * (needed - 1)
                credit_after = min(cap, self.credit + gain * needed)
                self.emit({'at': cross, 'phase': 'credit-zero',
                           'credit_before': credit_prev, 'credit_after': credit_after,
                           'debt_before': self.credit, 'gain': gain, 'open_us': needed,
                           'mode': 'idle' if idle else 'wait', 'exact': credit_after == 0,
                           'slot': window.index, 'window_start': window.start,
                           'window_end': window.end})
                self.credit = credit_after
                if cross < b:
                    self.credit = min(cap, self.credit + gain * (b - cross))
                return
        self.credit = min(cap, self.credit + gain * length)
