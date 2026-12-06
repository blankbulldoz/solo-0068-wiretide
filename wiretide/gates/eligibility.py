"""Find the next full-frame send interval without scanning individual ticks."""
from typing import NamedTuple

from .clock import Window


class Eligibility(NamedTuple):
    earliest: int | None
    reason: str
    window: Window


def admits_now(window, traffic_class, duration, now):
    return (window.start <= now and traffic_class in window.slot.classes
            and now + duration <= window.usable_until)


def scan_clock(clock, first_window, traffic_class, duration, width, stop_at=None):
    """Reproduce the original per-cycle scan over at most one full cycle.

    The first window that merely opens the class is returned even when the
    guard band leaves no room; a window that does not open the class is skipped.
    When ``stop_at`` bounds the scan, windows at or beyond it belong to the
    replacement table and must not be considered here.
    """
    candidate = first_window
    for _ in range(width):
        if stop_at is not None and candidate.start >= stop_at:
            return None
        if traffic_class in candidate.slot.classes:
            if candidate.start + duration <= candidate.usable_until:
                return candidate
            return None
        candidate = clock.after(candidate)
    return None


def eligibility(timeline, now, traffic_class, duration):
    """Qualify a queue head against the gate generation active at ``now``.

    At most one full cycle of the active table is examined. With a planned
    switch reached by the scan, the new table is examined for one full cycle so
    a frame enqueued before the effective instant can be admitted by it.
    """
    current = timeline.locate(now)
    if admits_now(current, traffic_class, duration, now):
        return Eligibility(now, 'eligible', current)
    reason = 'guard' if traffic_class in current.slot.classes else 'closed'
    if current.generation == 'old':
        match = scan_clock(timeline.old_clock, timeline.old_clock.after(current),
                           traffic_class, duration, len(timeline.old_clock.table.slots),
                           stop_at=timeline.effective_at)
        if match is None:
            match = scan_clock(timeline.new_clock, timeline.first_new_window(),
                               traffic_class, duration, len(timeline.new_clock.table.slots))
    else:
        clock = timeline.new_clock if current.generation == 'new' else timeline
        match = scan_clock(clock, clock.after(current), traffic_class, duration,
                           len(clock.table.slots))
    if match is None:
        return Eligibility(None, 'no-fitting-window', current)
    return Eligibility(match.start, reason, current)
