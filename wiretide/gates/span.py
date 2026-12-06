"""Merge adjacent open slots of one class into the interval it may actually use.

A single-slot table still treats every entry independently. A class that opts
into the continuous opening may start a frame in any open slot and let the
transmission run into following open slots, across the cycle seam. The guard
band belongs only to the last open slot before the class really closes, so an
interior slot's guard never interrupts a continuous transmission.
"""
from typing import NamedTuple

from .clock import Clock, Window


class Span(NamedTuple):
    traffic_class: int
    start: int
    end: int
    usable_until: int
    guard_slot: Window
    slots: tuple[Window, ...]
    bounded: bool

    @property
    def guard_band(self):
        return 0 if self.usable_until is None else self.end - self.usable_until

    @property
    def label(self):
        return 'bounded' if self.bounded else 'always-open'


def _window_at(clock: Clock, cycle: int, index: int) -> Window:
    width = len(clock.table.slots)
    wrap, local = divmod(index, width)
    return clock.window(cycle + wrap, local)


class SpanClock:
    """Answer continuous-open span questions while reusing the physical clock."""

    def __init__(self, clock: Clock):
        self.clock = clock
        self.width = len(clock.table.slots)
        self.cycle = clock.cycle
        self.table = clock.table

    def _is_open(self, cycle: int, index: int, traffic_class: int) -> bool:
        return traffic_class in _window_at(self.clock, cycle, index).slot.classes

    def span_starting_at(self, cycle: int, index: int, traffic_class: int) -> Span:
        """Build the maximal continuous-open span whose first open slot is given.

        Scans at most one full table. Visiting every slot open means the class
        never closes: there is no closing boundary in this cycle or the next, so
        the span is reported as always-open with no usable deadline.
        """
        first = _window_at(self.clock, cycle, index)
        slots = [first]
        step = 1
        while step <= self.width:
            candidate = _window_at(self.clock, cycle, index + step)
            if traffic_class not in candidate.slot.classes:
                guard_slot = slots[-1]
                return Span(traffic_class, first.start, candidate.start,
                            candidate.start - guard_slot.slot.guard, guard_slot,
                            tuple(slots), True)
            slots.append(candidate)
            step += 1
        # Every slot across a full cycle stays open: no closing boundary exists
        # in this cycle and none can appear in the next cycle either.
        return Span(traffic_class, first.start, first.start + self.cycle,
                    None, first, tuple(slots[:self.width]), False)

    def locate_span(self, time: int, traffic_class: int) -> Span:
        """Return the class span covering time, or the span that next opens."""
        current = self.clock.locate(time)
        if traffic_class in current.slot.classes:
            # Walk back to the first open slot of the same continuous run.
            back = 0
            while back < self.width:
                probe_index = current.index - (back + 1)
                if not self._is_open(current.cycle, probe_index, traffic_class):
                    break
                back += 1
            return self.span_starting_at(current.cycle, current.index - back, traffic_class)
        # Closed here: locate the first open slot at or after the current one,
        # scanning at most a full cycle (no arithmetic guess on slot indexes).
        for step in range(self.width):
            candidate = _window_at(self.clock, current.cycle, current.index + step)
            if traffic_class in candidate.slot.classes:
                return self.span_starting_at(candidate.cycle, candidate.index, traffic_class)
        return self.span_starting_at(current.cycle, current.index + self.width, traffic_class)

    def spans_from(self, time: int, traffic_class: int, limit: int):
        """Yield spans at or after time, stopping after bounded limit openings.

        Always-open spans repeat once per cycle so callers can still bound work;
        bounded runs stop once a real closing boundary has been observed.
        """
        span = self.locate_span(time, traffic_class)
        yielded = 0
        while yielded < limit:
            yield span
            yielded += 1
            if not span.bounded:
                next_time = span.start + self.cycle
            else:
                next_time = span.end
            span = self.locate_span(next_time, traffic_class)
