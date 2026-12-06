"""A copy is the physical unit that actually traverses egress ports.

An unprotected stream emits one copy per release on its sole path. A protected
stream emits two copies per release: an ``a`` (primary) copy and a ``b``
(redundant) copy. Both copies keep the original frame's release and deadline
and take part independently in every egress's real arbitration and backlog
competition, including shared suffixes after a mid-path merge.
"""
from dataclasses import dataclass


COPY_LABELS = ('a', 'b')


@dataclass(frozen=True)
class Copy:
    frame: object
    label: str
    path: tuple

    @property
    def stream(self):
        return self.frame.stream

    @property
    def number(self):
        return self.frame.number

    @property
    def release(self):
        return self.frame.release

    @property
    def id(self):
        return f'{self.frame.id}:{self.label}'

    @property
    def frame_id(self):
        return self.frame.id

    @property
    def deadline(self):
        return self.frame.deadline

    @property
    def ordering(self):
        return self.stream.id, self.number, self.label

    @property
    def sequence_number(self):
        """Wire number as observed at the sink, cycling from zero by modulus."""
        return (self.number - 1) % self.stream.protection.sequence_modulus


def expand_copies(frames):
    units = []
    for frame in frames:
        stream = frame.stream
        if stream.protection is None:
            units.append(Copy(frame, 'a', stream.path))
        else:
            units.append(Copy(frame, 'a', stream.path))
            units.append(Copy(frame, 'b', stream.protection.redundant_path))
    return tuple(units)
