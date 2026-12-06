"""Find the next full-frame send interval without scanning individual ticks."""
from typing import NamedTuple

from .clock import Window
from .span import SpanClock


class Eligibility(NamedTuple):
    earliest: int | None
    reason: str
    window: Window
    span: object = None
    mode: str = 'single'


def _single_eligibility(clock, now, traffic_class, duration):
    """Original per-slot rule: one entry must fully contain the transmission."""
    current = clock.locate(now)
    if traffic_class in current.slot.classes and now + duration <= current.usable_until:
        return Eligibility(now, 'eligible', current)
    width = len(clock.table.slots)
    for step in range(1, width + 1):
        cycles, index = divmod(current.index + step, width)
        future = clock.window(current.cycle + cycles, index)
        if traffic_class in future.slot.classes and future.start + duration <= future.usable_until:
            reason = 'guard' if traffic_class in current.slot.classes else 'closed'
            return Eligibility(future.start, reason, current)
    return Eligibility(None, 'no-fitting-window', current)


def _fitting_span(spans, begin, traffic_class, duration):
    """Scan distinct open runs over one cycle; span geometry repeats per cycle."""
    seen = set()
    for candidate in spans.spans_from(begin, traffic_class, len(spans.table.slots) + 1):
        key = candidate.start % spans.cycle
        if key in seen:
            return None
        seen.add(key)
        if not candidate.bounded:
            return candidate
        if candidate.start + duration <= candidate.usable_until:
            return candidate
    return None


def _continuous_eligibility(clock, now, traffic_class, duration):
    """Continuous openings may cross adjacent slots and the cycle seam."""
    spans = SpanClock(clock)
    current = clock.locate(now)
    span = spans.locate_span(now, traffic_class)
    if traffic_class in current.slot.classes:
        if not span.bounded:
            # Open in every slot: no closing boundary exists in this cycle and
            # none can appear in the next one, so any start time is accepted.
            return Eligibility(now, 'always-open', current, span, 'continuous')
        if now + duration <= span.usable_until:
            # Crossing an interior slot boundary is allowed; flag it when the
            # physical slot alone could not have held the frame.
            reason = 'eligible' if now + duration <= current.usable_until else 'span-cross'
            return Eligibility(now, reason, current, span, 'continuous')
        # The real closing boundary (last open slot's guard) blocks the frame.
        candidate = _fitting_span(spans, span.end, traffic_class, duration)
        if candidate is None:
            return Eligibility(None, 'no-fitting-window', current, span, 'continuous')
        return Eligibility(candidate.start,
                          'always-open' if not candidate.bounded else 'span-guard',
                          current, candidate, 'continuous')
    candidate = _fitting_span(spans, now, traffic_class, duration)
    if candidate is None:
        return Eligibility(None, 'no-fitting-window', current, span, 'continuous')
    return Eligibility(candidate.start,
                      'always-open' if not candidate.bounded else 'closed',
                      current, candidate, 'continuous')


def eligibility(clock, now, traffic_class, duration):
    if clock.table.mode_of(traffic_class) == 'continuous':
        return _continuous_eligibility(clock, now, traffic_class, duration)
    return _single_eligibility(clock, now, traffic_class, duration)
