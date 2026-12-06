"""Build a port directory and expose the scenario's directed topology."""
from wiretide.contracts import sequence, unique

from .link import parse_port


def parse_fabric(value):
    return unique((parse_port(item) for item in sequence(value, '端口', 1, 14)), '端口标识')


def describe_fabric(ports):
    rows = []
    for port in sorted(ports.values(), key=lambda item: item.id):
        row = {'port': port.id, 'source': port.source, 'target': port.target,
               'cycle': port.table.cycle, 'phase': port.table.phase,
               'rate_mbps': port.rate_mbps, 'propagation': port.propagation,
               'queue_bytes': port.queue_bytes}
        if port.preemption is not None:
            cfg = port.preemption
            row['preemption'] = {'min_fragment_bytes': cfg.min_fragment_bytes,
                                 'fragment_granularity': cfg.fragment_granularity,
                                 'fragment_overhead': cfg.fragment_overhead}
        rows.append(row)
    return rows
