"""Build a port directory and expose the scenario's directed topology."""
from wiretide.contracts import sequence, unique

from .link import parse_port


def switch_summary(port):
    plan = port.switch
    if plan is None:
        return None
    return {'planned_at': plan.planned_at, 'cycle': plan.cycle,
            'slots': [{'duration': slot.duration, 'open': sorted(slot.classes), 'guard': slot.guard}
                      for slot in plan.slots]}


def parse_fabric(value):
    return unique((parse_port(item) for item in sequence(value, '端口', 1, 14)), '端口标识')


def describe_fabric(ports):
    return [{'port': port.id, 'source': port.source, 'target': port.target,
             'cycle': port.table.cycle, 'phase': port.table.phase,
             'rate_mbps': port.rate_mbps, 'propagation': port.propagation,
             'queue_bytes': port.queue_bytes, 'switch': switch_summary(port)}
            for port in sorted(ports.values(), key=lambda item: item.id)]
