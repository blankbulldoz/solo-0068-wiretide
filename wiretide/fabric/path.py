"""Resolve ordered and connected egress ports for a traffic class."""
from wiretide.contracts import InputError, identifier, sequence


def resolve_path(raw, ports, traffic_class):
    ids = tuple(identifier(part, '路径端口') for part in sequence(raw, '路径', 1, 8))
    if len(set(ids)) != len(ids):
        raise InputError('帧路径不能重复经过同一出口')
    if any(part not in ports for part in ids):
        raise InputError('路径引用不存在的出口')
    path = tuple(ports[part] for part in ids)
    for first, second in zip(path, path[1:]):
        if first.target != second.source:
            raise InputError(f'路径不连续：{first.id} → {second.id}')
    if any(traffic_class not in port.queue_bytes for port in path):
        raise InputError(f'路径中存在未配置类别 {traffic_class} 的出口')
    return path
