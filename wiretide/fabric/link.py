"""A directed egress port owns line rate, link delay and queue capacities."""
from dataclasses import dataclass

from wiretide.contracts import InputError, identifier, integer, sequence, shape
from wiretide.gates.table import Table, parse_table


@dataclass(frozen=True)
class Preemption:
    """Optional per-port frame preemption: legal fragment boundary rules."""
    min_fragment_bytes: int
    fragment_granularity: int
    fragment_overhead: int


@dataclass(frozen=True)
class Port:
    id: str
    source: str
    target: str
    rate_mbps: int
    propagation: int
    queue_bytes: dict[int, int]
    table: Table
    preemption: Preemption | None = None

    def duration(self, octets):
        return (octets * 8 + self.rate_mbps - 1) // self.rate_mbps


def parse_preemption(value):
    shape(value, ('min_fragment_bytes', 'fragment_granularity', 'fragment_overhead'))
    granularity = integer(value['fragment_granularity'], '分片粒度', 1, 10_000)
    minimum = integer(value['min_fragment_bytes'], '最小分片字节', 1, 10_000)
    if minimum % granularity:
        raise InputError('最小分片字节应为分片粒度的整数倍')
    return Preemption(minimum, granularity,
                      integer(value['fragment_overhead'], '分片额外开销', 0, 10_000))


def parse_port(value):
    shape(value, ('id', 'source', 'target', 'rate_mbps', 'propagation', 'queues', 'gate'),
          ('preemption',))
    port_id = identifier(value['id'], '端口')
    source = identifier(value['source'], '源节点')
    target = identifier(value['target'], '目标节点')
    if source == target:
        raise InputError(f'{port_id} 的源和目标节点相同')
    queues = {}
    for queue in sequence(value['queues'], '队列', 1, 8):
        shape(queue, ('class', 'bytes'))
        kind = integer(queue['class'], '队列类别', 0, 7)
        if kind in queues:
            raise InputError(f'{port_id} 的类别 {kind} 重复')
        queues[kind] = integer(queue['bytes'], '队列字节预算', 1, 100_000)
    preemption = parse_preemption(value['preemption']) if 'preemption' in value else None
    return Port(port_id, source, target, integer(value['rate_mbps'], '线速', 1, 100_000),
                integer(value['propagation'], '传播时间', 0, 10_000), queues,
                parse_table(value['gate'], queues.keys()), preemption)
