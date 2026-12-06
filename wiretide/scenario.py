"""Parse, cross-check and bound a complete packet replay request."""
from dataclasses import dataclass

from wiretide.contracts import MAX_COST, MAX_FRAMES, MAX_TIME, InputError, integer, sequence, shape, unique
from wiretide.fabric.topology import parse_fabric
from wiretide.traffic.copy import expand_copies
from wiretide.traffic.frame import expand_frames
from wiretide.traffic.stream import parse_stream


@dataclass(frozen=True)
class Scenario:
    title: str
    horizon: int
    ports: dict
    streams: dict
    frames: tuple
    units: tuple


def parse_scenario(value):
    shape(value, ('title', 'horizon', 'ports', 'streams'))
    title = value['title']
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80:
        raise InputError('场景标题应为 1 至 80 字')
    horizon = integer(value['horizon'], '回放时限', 1, MAX_TIME)
    ports = parse_fabric(value['ports'])
    streams = unique((parse_stream(item, ports, horizon)
                      for item in sequence(value['streams'], '流', 1, 40)), '流标识')
    frames = expand_frames(streams)
    if len(frames) > MAX_FRAMES:
        raise InputError('展开后的帧数超过上限')
    units = expand_copies(frames)
    hops = sum(len(unit.path) for unit in units)
    maximum_checks = 2 * hops * sum(len(port.queue_bytes) * len(port.table.slots) for port in ports.values())
    if maximum_checks > MAX_COST:
        raise InputError('回放规模超过预算，请缩短释放计划或拆分场景')
    return Scenario(title, horizon, ports, streams, frames, units)
