"""Joint admission contract.

An admission request keeps the existing scenario contract for the fixed link
(ports, gate tables, queues and existing streams) and adds a finite set of new
periodic streams.  Each new stream declares the fixed traffic parameters and a
finite list of allowed *first-release offsets*; the entry enumerates the
Cartesian product and replays every joint offset table with the same engine.

The module is deliberately strict about input shape: malformed requests raise
``InputError`` (HTTP 400), while candidates that cannot be expanded inside the
fixed replay horizon are recorded as range exclusions rather than crashing the
search.
"""
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import product

from wiretide.contracts import (MAX_FRAMES, MAX_TIME, InputError, identifier,
                                integer, sequence, shape)
from wiretide.fabric.path import resolve_path
from wiretide.scenario import parse_scenario

DEFAULT_MAX_COMBINATIONS = 256
HARD_MAX_COMBINATIONS = 2048
MAX_ADMISSION_STREAMS = 8
MAX_CANDIDATES = 8

ADMISSION_VERSION = 'wiretide-admission-1'


@dataclass(frozen=True)
class AdmissionStream:
    id: str
    traffic_class: int
    octets: int
    deadline: int
    path: tuple[str, ...]
    period: int
    count: int
    candidates: tuple[int, ...]
    viable: tuple[int, ...]
    range_excluded: tuple[dict, ...] = field(default=())


@dataclass(frozen=True)
class AdmissionPlan:
    streams: tuple[AdmissionStream, ...]
    max_combinations: int

    @property
    def space_size(self) -> int:
        size = 1
        for stream in self.streams:
            size *= len(stream.viable)
        return size

    def offset_ids(self) -> tuple[str, ...]:
        return tuple(stream.id for stream in self.streams)


@dataclass(frozen=True)
class AdmissionRequest:
    raw: dict
    base_raw: dict
    base_scenario: object
    plan: AdmissionPlan


def parse_admission(value) -> AdmissionRequest:
    # ``title`` is optional document metadata for checked-in request files; the
    # computed link identity comes from the embedded scenario.
    shape(value, ('scenario', 'admission'), optional=('title',))
    base_raw = value['scenario']
    # Parsing the base through the public scenario contract guarantees the same
    # port/gate/queue/path bounds as a normal replay.
    base_scenario = parse_scenario(base_raw)

    raw_plan = value['admission']
    shape(raw_plan, ('streams',), optional=('limits',))
    raw_streams = sequence(raw_plan['streams'], '准入新流', 1, MAX_ADMISSION_STREAMS)

    base_ids = set(base_scenario.streams)
    streams: list[AdmissionStream] = []
    seen: set[str] = set()
    new_frame_total = 0
    horizon = base_scenario.horizon

    for item in raw_streams:
        shape(item, ('id', 'class', 'bytes', 'deadline', 'path',
                     'period', 'count', 'candidates'))
        sid = identifier(item['id'], '新流标识')
        if sid in seen or sid in base_ids:
            raise InputError(f'准入新流标识与已有流或其他新流重复：{sid}')
        seen.add(sid)

        traffic_class = integer(item['class'], '新流类别', 0, 7)
        octets = integer(item['bytes'], '新流线上字节', 1, 10_000)
        deadline = integer(item['deadline'], '新流相对期限', 1, MAX_TIME)
        path_ids = tuple(sequence(item['path'], f'新流 {sid} 的路径', 1, 8))
        # Reuse the fixed-path/queue contract: adjacency and per-hop class queues.
        resolve_path(list(path_ids), base_scenario.ports, traffic_class)
        period = integer(item['period'], f'新流 {sid} 的周期', 1, horizon)
        count = integer(item['count'], f'新流 {sid} 的释放次数', 1, MAX_FRAMES)
        candidates = tuple(
            integer(offset, f'新流 {sid} 的首发偏移', 0, horizon - 1)
            for offset in sequence(item['candidates'], f'新流 {sid} 的首发偏移候选',
                                   1, MAX_CANDIDATES))
        if len(set(candidates)) != len(candidates):
            raise InputError(f'新流 {sid} 的首发偏移候选重复')

        new_frame_total += count
        viable: list[int] = []
        range_excluded: list[dict] = []
        for offset in candidates:
            last_release = offset + period * (count - 1)
            if last_release >= horizon:
                range_excluded.append({
                    'offset': offset,
                    'last_release': last_release,
                    'reason': 'release-span-beyond-horizon',
                    'message': f'首发 {offset} + 周期 {period} ×（次数 {count} - 1）'
                               f'= 末次释放 {last_release}，超出回放时限 {horizon}',
                })
            else:
                viable.append(offset)

        streams.append(AdmissionStream(
            id=sid, traffic_class=traffic_class, octets=octets, deadline=deadline,
            path=path_ids, period=period, count=count, candidates=candidates,
            viable=tuple(viable), range_excluded=tuple(range_excluded)))

    if len(base_scenario.frames) + new_frame_total > MAX_FRAMES:
        raise InputError('加入全部新流后展开帧数超过上限')

    limits = raw_plan.get('limits', {})
    shape(limits, (), optional=('max_combinations',))
    if 'max_combinations' in limits:
        budget = integer(limits['max_combinations'], '组合验算预算', 1,
                         HARD_MAX_COMBINATIONS)
    else:
        budget = DEFAULT_MAX_COMBINATIONS

    return AdmissionRequest(raw=value, base_raw=base_raw,
                            base_scenario=base_scenario,
                            plan=AdmissionPlan(streams=tuple(streams),
                                               max_combinations=budget))


def build_scenario_raw(base_raw: dict, pairs) -> dict:
    """Build a concrete replay scenario from ``(AdmissionStream, offset)`` pairs."""
    raw = deepcopy(base_raw)
    added = []
    for stream, offset in pairs:
        added.append({
            'id': stream.id,
            'class': stream.traffic_class,
            'bytes': stream.octets,
            'deadline': stream.deadline,
            'path': list(stream.path),
            'releases': {'first': offset, 'period': stream.period,
                         'count': stream.count},
        })
    raw['streams'] = list(base_raw['streams']) + added
    return raw


def iter_combinations(plan: AdmissionPlan):
    """Yield ``(index, offsets_by_id, pairs)`` in deterministic lex order."""
    ids = plan.offset_ids()
    for index, offsets in enumerate(product(*(stream.viable for stream in plan.streams))):
        offset_map = dict(zip(ids, offsets))
        pairs = tuple(zip(plan.streams, offsets))
        yield index, offset_map, pairs


def offset_label(offset_map: dict, ids) -> str:
    return '|'.join(f'{sid}={offset_map[sid]}' for sid in ids)
