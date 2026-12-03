"""Locate half-open gate intervals on the signed cycle clock."""
from bisect import bisect_right
from itertools import accumulate
from typing import NamedTuple

from .table import Slot, Table


class Window(NamedTuple):
    cycle: int
    index: int
    start: int
    end: int
    slot: Slot

    @property
    def usable_until(self):
        return self.end - self.slot.guard


class Clock:
    def __init__(self, table: Table):
        self.table = table
        self.ends = tuple(accumulate(slot.duration for slot in table.slots))
        self.cycle = self.ends[-1]

    def window(self, cycle, index):
        origin = self.table.phase + cycle * self.cycle
        start = 0 if index == 0 else self.ends[index - 1]
        return Window(cycle, index, origin + start, origin + self.ends[index], self.table.slots[index])

    def locate(self, time):
        cycle, position = divmod(time - self.table.phase, self.cycle)
        return self.window(cycle, bisect_right(self.ends, position))
