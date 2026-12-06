"""Optional dual-path protection: a second path and a modular receive window."""
from dataclasses import dataclass

from wiretide.contracts import InputError, integer, shape
from wiretide.fabric.path import resolve_path


@dataclass(frozen=True)
class Protection:
    redundant_path: tuple
    sequence_modulus: int
    receive_window: int

    @property
    def safe_against_reuse(self):
        """A guard gap must exist so an old copy cannot reuse a live number."""
        return self.receive_window < self.sequence_modulus


def parse_protection(value, ports, traffic_class):
    shape(value, ('redundant_path', 'sequence_modulus', 'receive_window'))
    redundant_path = resolve_path(value['redundant_path'], ports, traffic_class)
    modulus = integer(value['sequence_modulus'], '序号模数', 2, 256)
    window = integer(value['receive_window'], '接收窗长度', 1, modulus)
    return Protection(redundant_path, modulus, window)


def validate_pair(primary, protection, stream_id):
    if len(protection.redundant_path) != len(primary):
        raise InputError(f'{stream_id} 的冗余路径与主路径跳数不一致')
    if protection.redundant_path[0].source != primary[0].source:
        raise InputError(f'{stream_id} 的两条路径必须从同一源节点分叉')
    if protection.redundant_path[-1].target != primary[-1].target:
        raise InputError(f'{stream_id} 的两条路径必须汇合到同一目的节点')
    if tuple(port.id for port in protection.redundant_path) == tuple(port.id for port in primary):
        raise InputError(f'{stream_id} 的冗余路径不能与主路径相同')
    if protection.redundant_path[0] == primary[0]:
        raise InputError(f'{stream_id} 的双发必须在首跳分叉到不同出口')
    # Mid-path merges are allowed: shared suffixes keep both copies in the real
    # arbitration and backlog contention of every common egress.
