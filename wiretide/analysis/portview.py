"""Show a bounded gate interval and filter the actual events for one port."""
from wiretide.contracts import InputError, integer
from wiretide.engine.journal import window_data
from wiretide.gates.clock import Clock


def select_port(scenario, name):
    if not isinstance(name, str) or name not in scenario.ports:
        raise InputError('未找到该出口')
    return scenario.ports[name]


def gate_view(scenario, name, stamp):
    port = select_port(scenario, name)
    clock = Clock(port.table)
    window = clock.locate(integer(stamp, '查看时刻', 0, scenario.horizon))
    return {'port': name, 'period': clock.cycle, 'phase': port.table.phase,
            'window': window_data(window), 'rate_mbps': port.rate_mbps}


def port_events(result, name):
    events = [event for event in result['events'] if event['port'] == name]
    sends = [event for event in events if event['kind'] == 'send']
    fragments = [event['fragment'] for event in sends if 'fragment' in event]
    return {'port': name, 'events': events,
            'busy_us': sum(min(event['end'], result['horizon']) - event['at'] for event in sends),
            'payload_bytes': sum(fragment['payload'] for fragment in fragments),
            'overhead_bytes': sum(fragment['overhead'] for fragment in fragments),
            'preemptions': sum(1 for event in events if event['kind'] == 'preempt')}
