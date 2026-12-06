"""Build a port directory and expose the scenario's directed topology."""
from wiretide.contracts import sequence, unique
from wiretide.fabric.credit import credit_description

from .link import parse_port


def parse_fabric(value):
    return unique((parse_port(item) for item in sequence(value, '端口', 1, 14)), '端口标识')


def describe_fabric(ports):
    return [{'port': port.id, 'source': port.source, 'target': port.target,
             'cycle': port.table.cycle, 'phase': port.table.phase,
             'rate_mbps': port.rate_mbps, 'propagation': port.propagation,
             'queue_bytes': port.queue_bytes,
             'credit': {str(kind): credit_description(config)
                        for kind, config in sorted(port.credit.items())}}
            for port in sorted(ports.values(), key=lambda item: item.id)]
