"""A stream binds traffic class, explicit path, frame size and deadline."""
from dataclasses import dataclass

from wiretide.contracts import MAX_TIME, identifier, integer, shape
from wiretide.fabric.link import Port
from wiretide.fabric.path import resolve_path

from .releases import parse_releases


@dataclass(frozen=True)
class Stream:
    id: str
    traffic_class: int
    octets: int
    deadline: int
    path: tuple[Port, ...]
    releases: tuple[int, ...]


def parse_stream(value, ports, horizon):
    shape(value, ('id', 'class', 'bytes', 'deadline', 'path', 'releases'))
    kind = integer(value['class'], '流类别', 0, 7)
    return Stream(identifier(value['id'], '流标识'), kind, integer(value['bytes'], '线上帧字节', 1, 10_000),
                  integer(value['deadline'], '相对期限', 1, MAX_TIME),
                  resolve_path(value['path'], ports, kind), parse_releases(value['releases'], horizon))
