"""Show a bounded gate interval and filter the actual events for one port."""
from wiretide.contracts import InputError, integer
from wiretide.engine.journal import window_data
from wiretide.fabric.topology import switch_summary
from wiretide.gates.clock import Clock, GateTimeline


def select_port(scenario, name):
    if not isinstance(name, str) or name not in scenario.ports:
        raise InputError('未找到该出口')
    return scenario.ports[name]


def build_timeline(port):
    return GateTimeline(port.table, port.switch) if port.switch else Clock(port.table)


def gate_view(scenario, name, stamp):
    port = select_port(scenario, name)
    timeline = build_timeline(port)
    when = integer(stamp, '查看时刻', 0, scenario.horizon)
    window = timeline.locate(when)
    result = {'port': name, 'period': port.table.cycle, 'phase': port.table.phase,
              'window': window_data(window), 'rate_mbps': port.rate_mbps,
              'switch': switch_summary(port)}
    if port.switch is not None:
        result['effective_at'] = timeline.effective_at
        result['new_period'] = port.switch.cycle
        result['new_phase'] = timeline.effective_at
        result['active_table'] = 'old' if when < timeline.effective_at else 'new'
    return result


def port_events(result, name):
    events = [event for event in result['events'] if event['port'] == name]
    return {'port': name, 'events': events, 'busy_us': sum(
        min(event['end'], result['horizon']) - event['at'] for event in events if event['kind'] == 'send')}
