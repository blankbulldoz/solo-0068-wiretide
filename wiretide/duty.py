"""Generate the duty-review two-hop continuous-preemption replay scenario.

One burst: a long background frame on the preemption-enabled first hop is cut
twice by control frames and paused once by the gate close; at the second hop
one control frame ends exactly at the window's usable end while the next one
misses the same class window by a single microsecond. The burst repeats every
``period`` µs so a 1.8 s horizon replays the pattern under the frame budget.
"""
import argparse
import json
from pathlib import Path

UP_GATE = [{'duration': 60, 'open': [7, 0], 'guard': 10},
           {'duration': 32, 'open': [0], 'guard': 0},
           {'duration': 8, 'open': [], 'guard': 0}]
DOWN_GATE = [{'duration': 30, 'open': [7], 'guard': 0},
             {'duration': 19, 'open': [7], 'guard': 0},
             {'duration': 90, 'open': [0], 'guard': 0},
             {'duration': 11, 'open': [], 'guard': 0}]
PREEMPTION = {'min_fragment_bytes': 125, 'fragment_granularity': 125,
              'fragment_overhead': 25}


def burst_scenario(horizon=1_800_000, period=21_000):
    count = (horizon - 1 - 30) // period + 1
    queues = [{'class': 7, 'bytes': 1000}, {'class': 0, 'bytes': 2000}]
    return {
        'title': '连续抢占 · 值班回放',
        'horizon': horizon,
        'ports': [
            {'id': 'up', 'source': 'cell', 'target': 'bridge', 'rate_mbps': 100,
             'propagation': 2, 'queues': queues,
             'gate': {'phase': 0, 'slots': UP_GATE}, 'preemption': PREEMPTION},
            {'id': 'down', 'source': 'bridge', 'target': 'drive', 'rate_mbps': 100,
             'propagation': 2, 'queues': queues,
             'gate': {'phase': 0, 'slots': DOWN_GATE}},
        ],
        'streams': [
            {'id': 'bulk', 'class': 0, 'bytes': 1000, 'deadline': 300,
             'path': ['up', 'down'],
             'releases': {'first': 0, 'period': period, 'count': count}},
            {'id': 'ctrl-a', 'class': 7, 'bytes': 100, 'deadline': 40,
             'path': ['up', 'down'],
             'releases': {'first': 2, 'period': period, 'count': count}},
            {'id': 'ctrl-b', 'class': 7, 'bytes': 100, 'deadline': 100,
             'path': ['up', 'down'],
             'releases': {'first': 30, 'period': period, 'count': count}},
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--horizon', type=int, default=1_800_000)
    parser.add_argument('--period', type=int, default=21_000)
    parser.add_argument('--out', type=Path)
    options = parser.parse_args()
    text = json.dumps(burst_scenario(options.horizon, options.period),
                      ensure_ascii=False, indent=2) + '\n'
    if options.out is None:
        print(text, end='')
    else:
        options.out.write_text(text, encoding='utf-8')


if __name__ == '__main__':
    main()
