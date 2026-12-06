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
    continuous_classes: frozenset[int] = frozenset()

    @property
    def cycle(self):
        return sum(slot.duration for slot in self.slots)

    def mode_of(self, traffic_class):
        """Legacy per-slot judgement unless the class opts into continuous openings."""
        return 'continuous' if traffic_class in self.continuous_classes else 'single'


def parse_table(value, classes):
    shape(value, ('phase', 'slots'), ('continuous',))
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
    continuous = frozenset()
    if 'continuous' in value:
        continuous_classes = [integer(k, '连续开门类别', 0, 7)
                              for k in sequence(value['continuous'], '连续开门类别', 0, 8)]
        if len(set(continuous_classes)) != len(continuous_classes):
            raise InputError('连续开门类别重复')
        continuous = frozenset(continuous_classes)
        if not continuous.issubset(classes):
            raise InputError('连续开门类别未配置队列')
    return Table(integer(value['phase'], '周期相位', 0, cycle - 1), tuple(slots), continuous)
