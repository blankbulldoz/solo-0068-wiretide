"""Locate half-open gate intervals on the signed cycle clock."""
from bisect import bisect_right
from itertools import accumulate
from typing import NamedTuple

from .table import Slot, Table, SwitchPlan


class Window(NamedTuple):
    cycle: int
    index: int
    start: int
    end: int
    slot: Slot
    generation: str = 'current'

    @property
    def usable_until(self):
        return self.end - self.slot.guard


class Clock:
    def __init__(self, table: Table, generation: str = 'current'):
        self.table = table
        self.generation = generation
        self.ends = tuple(accumulate(slot.duration for slot in table.slots))
        self.cycle = self.ends[-1]

    def window(self, cycle, index):
        origin = self.table.phase + cycle * self.cycle
        start = 0 if index == 0 else self.ends[index - 1]
        return Window(cycle, index, origin + start, origin + self.ends[index],
                      self.table.slots[index], self.generation)

    def locate(self, time):
        cycle, position = divmod(time - self.table.phase, self.cycle)
        return self.window(cycle, bisect_right(self.ends, position))

    def after(self, window):
        """Return the window immediately following the given one on this clock."""
        index = window.index + 1
        if index < len(self.table.slots):
            return self.window(window.cycle, index)
        return self.window(window.cycle + 1, 0)


def next_cycle_start(table: Table, time):
    """Earliest local cycle start of the table that is greater than or equal to time."""
    return table.phase + ((time - table.phase + table.cycle - 1) // table.cycle) * table.cycle


class GateTimeline:
    """Two clock phases on one egress: the old table until effective_at, the new table from it.

    The new table's phase is the actual effective instant, so its first cycle is
    counted from that instant as cycle zero, regardless of the old table's phase.
    """

    def __init__(self, table: Table, plan: SwitchPlan):
        self.table = table
        self.plan = plan
        self.effective_at = next_cycle_start(table, plan.planned_at)
        self.old_clock = Clock(table, 'old')
        self.new_clock = Clock(Table(self.effective_at, plan.slots), 'new')

    def locate(self, time):
        if time < self.effective_at:
            return self.old_clock.locate(time)
        return self.new_clock.locate(time)

    def first_new_window(self):
        return self.new_clock.window(0, 0)
