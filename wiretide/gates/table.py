"""Input representation for periodic egress gate entries and planned switches."""
from dataclasses import dataclass

from wiretide.contracts import MAX_TIME, InputError, integer, sequence, shape


@dataclass(frozen=True)
class Slot:
    duration: int
    classes: frozenset[int]
    guard: int


@dataclass(frozen=True)
class Table:
    phase: int
    slots: tuple[Slot, ...]

    @property
    def cycle(self):
        return sum(slot.duration for slot in self.slots)


@dataclass(frozen=True)
class SwitchPlan:
    """A replacement gate table that a port adopts at its own cycle boundary."""

    planned_at: int
    slots: tuple[Slot, ...]

    @property
    def cycle(self):
        return sum(slot.duration for slot in self.slots)


def parse_slots(value, classes):
    slots = []
    for item in sequence(value, '门表条目', 1, 12):
        shape(item, ('duration', 'open', 'guard'))
        duration = integer(item['duration'], '条目长度', 1, MAX_TIME)
        guard = integer(item['guard'], '保护时间', 0, duration)
        open_classes = [integer(k, '队列类别', 0, 7)
                        for k in sequence(item['open'], '开放类别', 0, 8)]
        if len(set(open_classes)) != len(open_classes) or not set(open_classes).issubset(classes):
            raise InputError('门表开放类别重复或未配置队列')
        slots.append(Slot(duration, frozenset(open_classes), guard))
    return tuple(slots)


def parse_table(value, classes):
    shape(value, ('phase', 'slots'), ('switch',))
    slots = parse_slots(value['slots'], classes)
    cycle = sum(slot.duration for slot in slots)
    integer(cycle, '周期', 1, MAX_TIME)
    return Table(integer(value['phase'], '周期相位', 0, cycle - 1), slots)


def parse_switch(value, classes):
    shape(value, ('at', 'slots'))
    planned_at = integer(value['at'], '切换计划时刻', 0, MAX_TIME)
    slots = parse_slots(value['slots'], classes)
    integer(sum(slot.duration for slot in slots), '新表周期', 1, MAX_TIME)
    return SwitchPlan(planned_at, slots)
