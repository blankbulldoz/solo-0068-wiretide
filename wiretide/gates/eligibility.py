"""Find the next full-frame send interval without scanning individual ticks."""
from typing import NamedTuple

from .clock import Window


class Eligibility(NamedTuple):
    earliest: int | None
    reason: str
    window: Window


def eligibility(clock, now, traffic_class, duration):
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
