"""Build a single run's engineering evidence and network context."""
from wiretide.engine.replay import Replay
from wiretide.fabric.topology import describe_fabric

from .outcomes import outcomes


def configuration_warnings(scenario):
    warnings = []
    for stream in scenario.streams.values():
        protection = stream.protection
        if protection is None:
            continue
        if not protection.safe_against_reuse:
            warnings.append({
                'stream': stream.id,
                'code': 'window-spans-full-modulus',
                'message': f'{stream.id} 的接收窗长度 {protection.receive_window} 等于序号模数 '
                           f'{protection.sequence_modulus}，配置无法排除旧副本跨过一个序号复用周期，'
                           '接收语义可能存在歧义',
                'modulus': protection.sequence_modulus,
                'receive_window': protection.receive_window})
    return warnings


def report(scenario):
    replay = Replay(scenario)
    events = replay.run()
    frames, totals, replay_warnings = outcomes(scenario, events, replay.receivers)
    warnings = configuration_warnings(scenario) + replay_warnings
    return {'title': scenario.title, 'horizon': scenario.horizon, 'ports': describe_fabric(scenario.ports),
            'frames': frames, 'events': events, 'totals': totals, 'warnings': warnings,
            'receivers': [receiver.describe() for receiver in replay.receivers.values()]}
