"""A directed egress port owns line rate, link delay and queue capacities."""
from dataclasses import dataclass, field

from wiretide.contracts import InputError, identifier, integer, sequence, shape
from wiretide.fabric.credit import CreditConfig, parse_credit
from wiretide.gates.table import Table, parse_table


@dataclass(frozen=True)
class Port:
    id: str
    source: str
    target: str
    rate_mbps: int
    propagation: int
    queue_bytes: dict[int, int]
    table: Table
    credit: dict[int, CreditConfig] = field(default_factory=dict)

    def duration(self, octets):
        return (octets * 8 + self.rate_mbps - 1) // self.rate_mbps


def parse_port(value):
    shape(value, ('id', 'source', 'target', 'rate_mbps', 'propagation', 'queues', 'gate'))
    port_id = identifier(value['id'], '端口')
    source = identifier(value['source'], '源节点')
    target = identifier(value['target'], '目标节点')
    if source == target:
        raise InputError(f'{port_id} 的源和目标节点相同')
    queues = {}
    credit = {}
    for queue in sequence(value['queues'], '队列', 1, 8):
        shape(queue, ('class', 'bytes'), optional=('credit',))
        kind = integer(queue['class'], '队列类别', 0, 7)
        if kind in queues:
            raise InputError(f'{port_id} 的类别 {kind} 重复')
        queues[kind] = integer(queue['bytes'], '队列字节预算', 1, 100_000)
        if 'credit' in queue:
            credit[kind] = parse_credit(queue['credit'])
    return Port(port_id, source, target, integer(value['rate_mbps'], '线速', 1, 100_000),
                integer(value['propagation'], '传播时间', 0, 10_000), queues,
                parse_table(value['gate'], queues.keys()), credit)
