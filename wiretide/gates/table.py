"""Input representation for periodic egress gate entries."""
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


def parse_table(value, classes):
    shape(value, ('phase', 'slots'))
    slots = []
    for item in sequence(value['slots'], '门表条目', 1, 12):
        shape(item, ('duration', 'open', 'guard'))
        duration = integer(item['duration'], '条目长度', 1, MAX_TIME)
        guard = integer(item['guard'], '保护时间', 0, duration)
        open_classes = [integer(k, '队列类别', 0, 7)
                        for k in sequence(item['open'], '开放类别', 0, 8)]
        if len(set(open_classes)) != len(open_classes) or not set(open_classes).issubset(classes):
            raise InputError('门表开放类别重复或未配置队列')
        slots.append(Slot(duration, frozenset(open_classes), guard))
    cycle = sum(slot.duration for slot in slots)
    integer(cycle, '周期', 1, MAX_TIME)
    return Table(integer(value['phase'], '周期相位', 0, cycle - 1), tuple(slots))
