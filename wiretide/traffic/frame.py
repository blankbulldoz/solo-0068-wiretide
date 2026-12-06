"""A released frame's identity and absolute deadline survive every hop."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Frame:
    stream: 'Stream'
    number: int
    release: int

    @property
    def id(self):
        return f'{self.stream.id}:{self.number}'

    @property
    def deadline(self):
        return self.release + self.stream.deadline

    @property
    def ordering(self):
        return self.stream.id, self.number

    @property
    def path(self):
        return self.stream.path


def expand_frames(streams):
    return tuple(Frame(stream, number, release)
                 for stream in sorted(streams.values(), key=lambda item: item.id)
                 for number, release in enumerate(stream.releases, 1))
