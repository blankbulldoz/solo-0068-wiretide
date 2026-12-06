"""Show a bounded gate interval and filter the actual events for one port."""
from wiretide.contracts import InputError, integer, shape
from wiretide.engine.journal import span_data, window_data
from wiretide.gates.clock import Clock
from wiretide.gates.eligibility import eligibility
from wiretide.gates.span import SpanClock


def select_port(scenario, name):
    if not isinstance(name, str) or name not in scenario.ports:
        raise InputError('未找到该出口')
    return scenario.ports[name]


def gate_view(scenario, name, stamp, traffic_class=None, duration=None):
    port = select_port(scenario, name)
    clock = Clock(port.table)
    moment = integer(stamp, '查看时刻', 0, scenario.horizon)
    window = clock.locate(moment)
    result = {'port': name, 'period': clock.cycle, 'phase': port.table.phase,
              'window': window_data(window), 'rate_mbps': port.rate_mbps,
              'continuous_classes': sorted(port.table.continuous_classes)}
    if traffic_class is None:
        return result
    kind = integer(traffic_class, '查询类别', 0, 7)
    if kind not in port.queue_bytes:
        raise InputError('查询类别未配置队列')
    span = SpanClock(clock).locate_span(moment, kind)
    result['class'] = kind
    result['mode'] = port.table.mode_of(kind)
    result['span'] = span_data(span)
    result['physical_open'] = kind in window.slot.classes
    if duration is not None:
        width = integer(duration, '帧长耗时', 1, 2_000_000)
        permit = eligibility(clock, moment, kind, width)
        result['eligibility'] = {'earliest': permit.earliest, 'reason': permit.reason,
                                 'mode': permit.mode,
                                 'span': span_data(permit.span) if permit.mode == 'continuous' else None}
    return result


def gate_request(scenario, request):
    shape(request, ('scenario', 'port', 'time'), ('class', 'duration'))
    return gate_view(scenario, request['port'], request['time'],
                     request.get('class'), request.get('duration'))


def port_events(result, name):
    events = [event for event in result['events'] if event['port'] == name]
    return {'port': name, 'events': events, 'busy_us': sum(
        min(event['end'], result['horizon']) - event['at'] for event in events if event['kind'] == 'send')}
