"""同刻事件验收：独立推导的两跳小场景，沿时间轴逐条核对回放证据。

针对的回归形态：同刻事件被重排后，按时总数碰巧不变，但丢错帧、选错队首
或留错等待证据。每个用例的期望事件按 PROJECT_SPEC.md 的模型规则手工推导
（推导过程写在用例注释里，不抄录回放输出），实际结果经由与 POST /api/replay
相同的入口 report(parse_scenario(...)) 取得。比较沿事件时间轴逐条进行，
失败时报告首个分歧的时刻、出口与字段，而不是只核对终态计数。

用法：
    python3 -m wiretide.acceptance            # 顺序运行全部用例
    python3 -m wiretide.acceptance converge   # 只运行单个用例
"""
import argparse
import json

from wiretide.analysis.report import report
from wiretide.scenario import parse_scenario


class Divergence(AssertionError):
    """实际回放与独立推导的证据在同一时刻出现分歧。"""


class _Missing:
    def __repr__(self):
        return '<缺失>'


MISSING = _Missing()


# --- 期望记录构造助手：字段与 engine.journal 发出的键一一对应 ---

def enq(at, frame, hop, port, cls, queued, prior, line_free, reason, earliest):
    return {'kind': 'enqueue', 'at': at, 'frame': frame, 'hop': hop, 'port': port,
            'class': cls, 'queued_bytes': queued, 'prior_bytes': prior,
            'line_free_at': line_free, 'gate_reason': reason, 'gate_earliest': earliest}


def snd(at, frame, hop, port, cls, end, arrival, window, queued):
    return {'kind': 'send', 'at': at, 'frame': frame, 'hop': hop, 'port': port,
            'class': cls, 'end': end, 'arrival': arrival, 'window': window,
            'queued_bytes': queued}


def drp(at, frame, hop, port, cls, queued, capacity, octets):
    return {'kind': 'drop', 'at': at, 'frame': frame, 'hop': hop, 'port': port,
            'class': cls, 'queued_bytes': queued, 'capacity': capacity, 'octets': octets}


def dlv(at, frame, cls):
    return {'kind': 'delivered', 'at': at, 'frame': frame, 'hop': None, 'port': None,
            'class': cls}


def win(cycle, slot, start, end, usable, opened):
    return {'cycle': cycle, 'slot': slot, 'start': start, 'end': end,
            'usable_until': usable, 'open': sorted(opened)}


def frm(identity, release, deadline, arrival, slack, status, cls, path):
    return {'id': identity, 'release': release, 'deadline': deadline, 'arrival': arrival,
            'slack': slack, 'status': status, 'class': cls, 'path': path}


# --- 用例：场景与独立推导的期望证据 ---

def _converge_scenario(zulu_release):
    return {
        'title': '同刻汇合 · 完成+抵达+释放+换条目',
        'horizon': 40,
        'ports': [
            {'id': 'up', 'source': 'entry', 'target': 'join', 'rate_mbps': 100,
             'propagation': 2,
             'queues': [{'class': 7, 'bytes': 200}, {'class': 4, 'bytes': 200}],
             'gate': {'phase': 0, 'slots': [{'duration': 40, 'open': [7, 4], 'guard': 0}]}},
            {'id': 'down', 'source': 'join', 'target': 'sink', 'rate_mbps': 100,
             'propagation': 3,
             'queues': [{'class': 7, 'bytes': 200}, {'class': 4, 'bytes': 300}],
             'gate': {'phase': 0, 'slots': [{'duration': 20, 'open': [4], 'guard': 0},
                                            {'duration': 20, 'open': [7, 4], 'guard': 0}]}},
        ],
        'streams': [
            {'id': 'alpha', 'class': 4, 'bytes': 100, 'deadline': 19,
             'path': ['down'], 'releases': [20]},
            {'id': 'carry', 'class': 4, 'bytes': 250, 'deadline': 30,
             'path': ['down'], 'releases': [0]},
            {'id': 'zulu', 'class': 7, 'bytes': 100, 'deadline': 21,
             'path': ['up', 'down'], 'releases': [zulu_release]},
        ],
    }


def converge():
    # 推导：100 Mb/s 下 100B→8µs、250B→20µs；up 传播 2µs，down 传播 3µs。
    # down 门表周期 40：条目0 [0,20) 仅开类别4，条目1 [20,40) 开类别7/4，t=20 换条目。
    # carry:1（250B）t=0 在 down 入队，0+20≤20 恰好填满条目0 → 0→20 占线，t=23 送达。
    # zulu:1 t=10 在 up 入队即发（10→18），传播 2 → t=20 抵达 down 第二跳。
    # alpha:1 t=20 本地释放，直接在 down 入队。
    # t=20 的 down 四事同刻：上一帧完成（free_at=20）、上游 zulu 抵达、本地 alpha
    # 释放、门表换条目。同刻先按帧身份入队（alpha:1 < zulu:1），再按严格优先级
    # 选队首发帧：zulu:1（类别7）20→28 先发，alpha:1（类别4）等线空后 28→36。
    # 期限：zulu:1 到达 31 = 释放10+期限21，踩线；alpha:1 到达 39 = 20+19，踩线；
    # carry:1 到达 23，余量 7。
    events = [
        enq(0, 'carry:1', 1, 'down', 4, 250, 0, 0, 'eligible', 0),
        snd(0, 'carry:1', 1, 'down', 4, 20, 23, win(0, 0, 0, 20, 20, [4]), 0),
        enq(10, 'zulu:1', 1, 'up', 7, 100, 0, 10, 'eligible', 10),
        snd(10, 'zulu:1', 1, 'up', 7, 18, 20, win(0, 0, 0, 40, 40, [4, 7]), 0),
        # t=20：四事同刻。先入队（按帧身份），后发帧（按类别优先级）。
        enq(20, 'alpha:1', 1, 'down', 4, 100, 0, 20, 'eligible', 20),
        enq(20, 'zulu:1', 2, 'down', 7, 100, 0, 20, 'eligible', 20),
        snd(20, 'zulu:1', 2, 'down', 7, 28, 31, win(0, 1, 20, 40, 40, [4, 7]), 0),
        dlv(23, 'carry:1', 4),
        snd(28, 'alpha:1', 1, 'down', 4, 36, 39, win(0, 1, 20, 40, 40, [4, 7]), 0),
        dlv(31, 'zulu:1', 7),
        dlv(39, 'alpha:1', 4),
    ]
    frames = [
        frm('alpha:1', 20, 39, 39, 0, 'on-time', 4, ['down']),
        frm('carry:1', 0, 30, 23, 7, 'on-time', 4, ['down']),
        frm('zulu:1', 10, 31, 31, 0, 'on-time', 7, ['up', 'down']),
    ]
    return _converge_scenario(10), {'events': events, 'frames': frames,
                                    'totals': {'on-time': 3}}


def converge_plus1():
    # 与 converge 的唯一差别：zulu 释放从 10 挪到 11（+1µs），抵达 down 变为 t=21。
    # t=20 线空时队首只有 alpha:1 → alpha 先占线 20→28；zulu:1 于 t=21 抵达时
    # 线已占至 28（等待证据 line_free_at=28），只能 28→36，t=39 送达，超过期限
    # 32（释放11+期限21）→ 晚到。同刻竞争的队首选择与按时结论同时翻转。
    events = [
        enq(0, 'carry:1', 1, 'down', 4, 250, 0, 0, 'eligible', 0),
        snd(0, 'carry:1', 1, 'down', 4, 20, 23, win(0, 0, 0, 20, 20, [4]), 0),
        enq(11, 'zulu:1', 1, 'up', 7, 100, 0, 11, 'eligible', 11),
        snd(11, 'zulu:1', 1, 'up', 7, 19, 21, win(0, 0, 0, 40, 40, [4, 7]), 0),
        enq(20, 'alpha:1', 1, 'down', 4, 100, 0, 20, 'eligible', 20),
        snd(20, 'alpha:1', 1, 'down', 4, 28, 31, win(0, 1, 20, 40, 40, [4, 7]), 0),
        enq(21, 'zulu:1', 2, 'down', 7, 100, 0, 28, 'eligible', 21),
        dlv(23, 'carry:1', 4),
        snd(28, 'zulu:1', 2, 'down', 7, 36, 39, win(0, 1, 20, 40, 40, [4, 7]), 0),
        dlv(31, 'alpha:1', 4),
        dlv(39, 'zulu:1', 7),
    ]
    frames = [
        frm('alpha:1', 20, 39, 31, 8, 'on-time', 4, ['down']),
        frm('carry:1', 0, 30, 23, 7, 'on-time', 4, ['down']),
        frm('zulu:1', 11, 32, 39, -7, 'late', 7, ['up', 'down']),
    ]
    return _converge_scenario(11), {'events': events, 'frames': frames,
                                    'totals': {'on-time': 2, 'late': 1}}


def _buffer_scenario(tail_release):
    return {
        'title': '缓冲边界 · 发帧起点才腾位',
        'horizon': 60,
        'ports': [
            {'id': 'up', 'source': 'entry', 'target': 'join', 'rate_mbps': 100,
             'propagation': 2,
             'queues': [{'class': 4, 'bytes': 300}],
             'gate': {'phase': 0, 'slots': [{'duration': 20, 'open': [4], 'guard': 0}]}},
            {'id': 'down', 'source': 'join', 'target': 'sink', 'rate_mbps': 100,
             'propagation': 0,
             'queues': [{'class': 7, 'bytes': 100}, {'class': 4, 'bytes': 200}],
             'gate': {'phase': 0, 'slots': [{'duration': 10, 'open': [7], 'guard': 0},
                                            {'duration': 10, 'open': [4], 'guard': 0}]}},
        ],
        'streams': [
            {'id': 'head', 'class': 4, 'bytes': 100, 'deadline': 40,
             'path': ['down'], 'releases': [0]},
            {'id': 'mid', 'class': 4, 'bytes': 100, 'deadline': 40,
             'path': ['down'], 'releases': [1]},
            {'id': 'tail', 'class': 4, 'bytes': 100, 'deadline': 60,
             'path': ['up', 'down'], 'releases': [tail_release]},
        ],
    }


def buffer():
    # 推导：100B→8µs。down 门表周期 20：条目0 [0,10) 仅开7，条目1 [10,20) 开4。
    # head:1 t=0 入队（类别4 被条目0 挡住 → earliest=10）；mid:1 t=1 入队，
    # 队列 200/200 占满。tail:1 经 up（0→8，传播2）于 t=10 抵达 down 第二跳。
    # t=10 同刻：tail 抵达与 head 发帧。先处理到达：缓冲仍按 200/200 计 →
    # tail 被丢弃；随后 head 才开始发帧（10→18），从此刻起才腾出 100 字节。
    # mid:1 在 t=18 发不完（18+8>20，条目1 [10,20) 容不下）→ 等下周期条目1，30→38。
    events = [
        enq(0, 'head:1', 1, 'down', 4, 100, 0, 0, 'closed', 10),
        enq(0, 'tail:1', 1, 'up', 4, 100, 0, 0, 'eligible', 0),
        snd(0, 'tail:1', 1, 'up', 4, 8, 10, win(0, 0, 0, 20, 20, [4]), 0),
        enq(1, 'mid:1', 1, 'down', 4, 200, 100, 1, 'closed', 10),
        # t=10：到达先于发帧 → tail 见满队被丢；head 发帧起点才腾出缓冲。
        drp(10, 'tail:1', 2, 'down', 4, 200, 200, 100),
        snd(10, 'head:1', 1, 'down', 4, 18, 18, win(0, 1, 10, 20, 20, [4]), 100),
        dlv(18, 'head:1', 4),
        snd(30, 'mid:1', 1, 'down', 4, 38, 38, win(1, 1, 30, 40, 40, [4]), 0),
        dlv(38, 'mid:1', 4),
    ]
    frames = [
        frm('head:1', 0, 40, 18, 22, 'on-time', 4, ['down']),
        frm('mid:1', 1, 41, 38, 3, 'on-time', 4, ['down']),
        frm('tail:1', 0, 60, None, None, 'dropped', 4, ['up', 'down']),
    ]
    return _buffer_scenario(0), {'events': events, 'frames': frames,
                                 'totals': {'on-time': 2, 'dropped': 1}}


def buffer_plus1():
    # 与 buffer 的唯一差别：tail 释放从 0 挪到 1（+1µs），抵达 down 变为 t=11。
    # t=10 head 发帧腾出 100 字节（200→100）；t=11 tail 抵达时缓冲已腾 →
    # 入队成功（100→200）。此后 mid 30→38、tail 50→58 依次发完，全部按时。
    # 同刻到达被丢 vs 晚 1µs 入队：丢帧结论翻转。
    events = [
        enq(0, 'head:1', 1, 'down', 4, 100, 0, 0, 'closed', 10),
        enq(1, 'mid:1', 1, 'down', 4, 200, 100, 1, 'closed', 10),
        enq(1, 'tail:1', 1, 'up', 4, 100, 0, 1, 'eligible', 1),
        snd(1, 'tail:1', 1, 'up', 4, 9, 11, win(0, 0, 0, 20, 20, [4]), 0),
        snd(10, 'head:1', 1, 'down', 4, 18, 18, win(0, 1, 10, 20, 20, [4]), 100),
        enq(11, 'tail:1', 2, 'down', 4, 200, 100, 18, 'eligible', 11),
        dlv(18, 'head:1', 4),
        snd(30, 'mid:1', 1, 'down', 4, 38, 38, win(1, 1, 30, 40, 40, [4]), 100),
        dlv(38, 'mid:1', 4),
        snd(50, 'tail:1', 2, 'down', 4, 58, 58, win(2, 1, 50, 60, 60, [4]), 0),
        dlv(58, 'tail:1', 4),
    ]
    frames = [
        frm('head:1', 0, 40, 18, 22, 'on-time', 4, ['down']),
        frm('mid:1', 1, 41, 38, 3, 'on-time', 4, ['down']),
        frm('tail:1', 1, 61, 58, 3, 'on-time', 4, ['up', 'down']),
    ]
    return _buffer_scenario(1), {'events': events, 'frames': frames,
                                 'totals': {'on-time': 3}}


def fallback():
    # 推导：100B→8µs。down 门表周期 20：条目0 [0,10) 仅开4，条目1 [10,20) 开7/4。
    # early:1（类别7）t=0 入队但被条目0 挡住（earliest=10）；late7:1 t=3 排在
    # 同队 early 之后（同队不越序）。norm:1 经 up（0→8，传播2）t=10 抵达 down。
    # t=10：类别7 队首 early 够格 → 10→18。t=18 时 late7 与 norm 在条目1
    # [10,20) 都发不完（18+8>20）→ 分别等 30 与 20。t=20：高优先级 late7 仍被
    # 门挡住（earliest=30），类别4 的 norm 照发 20→28（高优不可发时其他类别仍可
    # 参加）。t=30：late7 在下周期条目1 [30,40) 发出 30→38。
    # 期限：norm 到达 28 = 0+28 踩线；late7 到达 38 = 3+35 踩线；early 余 2。
    scenario = {
        'title': '优先级回退 · 同队不越序',
        'horizon': 40,
        'ports': [
            {'id': 'up', 'source': 'entry', 'target': 'join', 'rate_mbps': 100,
             'propagation': 2,
             'queues': [{'class': 7, 'bytes': 200}, {'class': 4, 'bytes': 200}],
             'gate': {'phase': 0, 'slots': [{'duration': 20, 'open': [7, 4], 'guard': 0}]}},
            {'id': 'down', 'source': 'join', 'target': 'sink', 'rate_mbps': 100,
             'propagation': 0,
             'queues': [{'class': 7, 'bytes': 200}, {'class': 4, 'bytes': 200}],
             'gate': {'phase': 0, 'slots': [{'duration': 10, 'open': [4], 'guard': 0},
                                            {'duration': 10, 'open': [7, 4], 'guard': 0}]}},
        ],
        'streams': [
            {'id': 'early', 'class': 7, 'bytes': 100, 'deadline': 20,
             'path': ['down'], 'releases': [0]},
            {'id': 'late7', 'class': 7, 'bytes': 100, 'deadline': 35,
             'path': ['down'], 'releases': [3]},
            {'id': 'norm', 'class': 4, 'bytes': 100, 'deadline': 28,
             'path': ['up', 'down'], 'releases': [0]},
        ],
    }
    events = [
        enq(0, 'early:1', 1, 'down', 7, 100, 0, 0, 'closed', 10),
        enq(0, 'norm:1', 1, 'up', 4, 100, 0, 0, 'eligible', 0),
        snd(0, 'norm:1', 1, 'up', 4, 8, 10, win(0, 0, 0, 20, 20, [4, 7]), 0),
        enq(3, 'late7:1', 1, 'down', 7, 200, 100, 3, 'closed', 10),
        enq(10, 'norm:1', 2, 'down', 4, 100, 0, 10, 'eligible', 10),
        snd(10, 'early:1', 1, 'down', 7, 18, 18, win(0, 1, 10, 20, 20, [4, 7]), 100),
        dlv(18, 'early:1', 7),
        # t=20：late7（7）被门挡到 30，norm（4）照发 —— 高优不可发时低类参加。
        snd(20, 'norm:1', 2, 'down', 4, 28, 28, win(1, 0, 20, 30, 30, [4]), 0),
        dlv(28, 'norm:1', 4),
        snd(30, 'late7:1', 1, 'down', 7, 38, 38, win(1, 1, 30, 40, 40, [4, 7]), 0),
        dlv(38, 'late7:1', 7),
    ]
    frames = [
        frm('early:1', 0, 20, 18, 2, 'on-time', 7, ['down']),
        frm('late7:1', 3, 38, 38, 0, 'on-time', 7, ['down']),
        frm('norm:1', 0, 28, 28, 0, 'on-time', 4, ['up', 'down']),
    ]
    return scenario, {'events': events, 'frames': frames, 'totals': {'on-time': 3}}


def _guard_scenario(fit_release):
    return {
        'title': '保护带起点 · 恰好容纳',
        'horizon': 40,
        'ports': [
            {'id': 'up', 'source': 'entry', 'target': 'join', 'rate_mbps': 100,
             'propagation': 0,
             'queues': [{'class': 4, 'bytes': 200}],
             'gate': {'phase': 0, 'slots': [{'duration': 20, 'open': [4], 'guard': 0}]}},
            {'id': 'down', 'source': 'join', 'target': 'sink', 'rate_mbps': 100,
             'propagation': 0,
             'queues': [{'class': 4, 'bytes': 200}],
             'gate': {'phase': 0, 'slots': [{'duration': 20, 'open': [4], 'guard': 4},
                                            {'duration': 20, 'open': [4], 'guard': 0}]}},
        ],
        'streams': [
            {'id': 'fit', 'class': 4, 'bytes': 100, 'deadline': 40,
             'path': ['up', 'down'], 'releases': [fit_release]},
        ],
    }


def guard_exact():
    # 推导：100B→8µs。down 条目0 [0,20) 保护带 4 → 可用至 16。fit:1 经 up
    # （0→8，传播0）t=8 抵达 down：8+8=16，恰好发至保护带起点 → 成立，8→16。
    events = [
        enq(0, 'fit:1', 1, 'up', 4, 100, 0, 0, 'eligible', 0),
        snd(0, 'fit:1', 1, 'up', 4, 8, 8, win(0, 0, 0, 20, 20, [4]), 0),
        enq(8, 'fit:1', 2, 'down', 4, 100, 0, 8, 'eligible', 8),
        snd(8, 'fit:1', 2, 'down', 4, 16, 16, win(0, 0, 0, 20, 16, [4]), 0),
        dlv(16, 'fit:1', 4),
    ]
    frames = [frm('fit:1', 0, 40, 16, 24, 'on-time', 4, ['up', 'down'])]
    return _guard_scenario(0), {'events': events, 'frames': frames,
                                'totals': {'on-time': 1}}


def guard_plus1():
    # 与 guard_exact 的唯一差别：fit 释放从 0 挪到 1（+1µs），t=9 抵达 down。
    # 9+8=17 > 16，当前条目容不下（即使下一条目也开4，模型要求当前条目完全
    # 容纳）→ 等条目1 [20,40)，earliest=20，20→28。发帧窗口结论翻转。
    events = [
        enq(1, 'fit:1', 1, 'up', 4, 100, 0, 1, 'eligible', 1),
        snd(1, 'fit:1', 1, 'up', 4, 9, 9, win(0, 0, 0, 20, 20, [4]), 0),
        enq(9, 'fit:1', 2, 'down', 4, 100, 0, 9, 'guard', 20),
        snd(20, 'fit:1', 2, 'down', 4, 28, 28, win(0, 1, 20, 40, 40, [4]), 0),
        dlv(28, 'fit:1', 4),
    ]
    frames = [frm('fit:1', 1, 41, 28, 13, 'on-time', 4, ['up', 'down'])]
    return _guard_scenario(1), {'events': events, 'frames': frames,
                                'totals': {'on-time': 1}}


CASES = {
    'converge': converge,
    'converge-plus1': converge_plus1,
    'buffer': buffer,
    'buffer-plus1': buffer_plus1,
    'fallback': fallback,
    'guard-exact': guard_exact,
    'guard-plus1': guard_plus1,
}


# --- 沿时间轴比较：报告首个分歧的时刻、出口与字段 ---

def _brief(value):
    return json.dumps(value, ensure_ascii=False)


def _check_events(name, expected, actual):
    for index, want in enumerate(expected):
        if index >= len(actual):
            raise Divergence(
                f'[{name}] 首个分歧：事件#{index} 期望 {_brief(want)}，'
                f'但实际事件流只有 {len(actual)} 条（期望 {len(expected)} 条）')
        got = actual[index]
        keys = [key for key in want if want[key] != got.get(key, MISSING)]
        if keys:
            fields = '；'.join(
                f"{key}: 期望 {want[key]!r}，实际 {got.get(key, MISSING)!r}" for key in keys)
            raise Divergence(
                f'[{name}] 首个分歧：事件#{index}'
                f'（期望 t={want.get("at")} 端口={want.get("port")}；'
                f'实际 t={got.get("at")} 端口={got.get("port")}）\n'
                f'  期望: {_brief(want)}\n  实际: {_brief(got)}\n  分歧字段: {fields}')
    if len(actual) > len(expected):
        extra = actual[len(expected)]
        raise Divergence(
            f'[{name}] 首个分歧：事件#{len(expected)} 实际多出 {_brief(extra)}'
            f'（实际 {len(actual)} 条，期望 {len(expected)} 条）')


def _check_frames(name, expected, actual):
    for index, want in enumerate(expected):
        got = actual[index] if index < len(actual) else None
        if got != want:
            raise Divergence(
                f'[{name}] 首个分歧：帧 {want["id"]} 的终态\n'
                f'  期望: {_brief(want)}\n  实际: {_brief(got)}')
    if len(actual) != len(expected):
        raise Divergence(f'[{name}] 帧数不符：实际 {len(actual)}，期望 {len(expected)}')


def _check_totals(name, expected, actual):
    if actual != expected:
        raise Divergence(f'[{name}] 计数分歧：期望 {_brief(expected)}，实际 {_brief(actual)}')


def run_case(name):
    scenario, expected = CASES[name]()
    result = report(parse_scenario(scenario))
    _check_events(name, expected['events'], result['events'])
    _check_frames(name, expected['frames'], result['frames'])
    _check_totals(name, expected['totals'], result['totals'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', nargs='?', default='all', choices=[*sorted(CASES), 'all'])
    options = parser.parse_args()
    names = sorted(CASES) if options.case == 'all' else [options.case]
    failed = 0
    for name in names:
        try:
            run_case(name)
        except Divergence as problem:
            failed += 1
            print(problem)
        else:
            print(f'{name}: ok')
    if failed:
        raise SystemExit(f'{failed}/{len(names)} 个用例未通过')


if __name__ == '__main__':
    main()
