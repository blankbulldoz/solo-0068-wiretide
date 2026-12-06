"""A stream binds traffic class, explicit path, frame size and deadline."""
from dataclasses import dataclass

from wiretide.contracts import MAX_TIME, identifier, integer, shape
from wiretide.fabric.link import Port
from wiretide.fabric.path import resolve_path

from .protection import parse_protection, validate_pair
from .releases import parse_releases


@dataclass(frozen=True)
class Stream:
    id: str
    traffic_class: int
    octets: int
    deadline: int
    path: tuple[Port, ...]
    releases: tuple[int, ...]
    protection: object = None

    @property
    def protected(self):
        return self.protection is not None


def parse_stream(value, ports, horizon):
    shape(value, ('id', 'class', 'bytes', 'deadline', 'path', 'releases'), ('protection',))
    kind = integer(value['class'], '流类别', 0, 7)
    stream_id = identifier(value['id'], '流标识')
    path = resolve_path(value['path'], ports, kind)
    protection = None
    if 'protection' in value:
        protection = parse_protection(value['protection'], ports, kind)
        validate_pair(path, protection, stream_id)
    return Stream(stream_id, kind, integer(value['bytes'], '线上帧字节', 1, 10_000),
                  integer(value['deadline'], '相对期限', 1, MAX_TIME),
                  path, parse_releases(value['releases'], horizon), protection)
