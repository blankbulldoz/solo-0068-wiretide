"""Expand explicit or periodic releases relative to the replay horizon."""
from wiretide.contracts import MAX_FRAMES, InputError, integer, sequence, shape


def parse_releases(value, horizon):
    if isinstance(value, list):
        releases = tuple(integer(t, '释放时间', 0, horizon - 1)
                         for t in sequence(value, '显式释放', 1, MAX_FRAMES))
        if tuple(sorted(releases)) != releases:
            raise InputError('显式释放时间必须非递减')
        return releases
    shape(value, ('first', 'period', 'count'))
    first = integer(value['first'], '首次释放', 0, horizon - 1)
    period = integer(value['period'], '释放周期', 1, horizon)
    count = integer(value['count'], '释放次数', 1, MAX_FRAMES)
    if first + period * (count - 1) >= horizon:
        raise InputError('周期释放超出回放范围')
    return tuple(first + i * period for i in range(count))
