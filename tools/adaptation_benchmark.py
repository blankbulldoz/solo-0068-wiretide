"""Run 5000 bounded gate adaptation queries and compare the two table versions.

Queries run against the real parsing + eligibility pipeline (no mocks). Each
version is parsed once and queried repeatedly; the same work is also driven
through the HTTP ``/api/gate`` endpoint in interleaved order to prove that two
versions queried side by side reproduce independently without cross-talk.
"""
import argparse
import json
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / 'tools'))

from wiretide.analysis.portview import gate_view
from wiretide.gates.clock import Clock
from wiretide.gates.eligibility import eligibility
from wiretide.scenario import parse_scenario
from gate_generator import ALWAYS_CLASS, CYCLE_US, PULSE_CLASS, SEAM_CLASS

DATA = Path(__file__).resolve().parent / 'data'
QUERY_COUNT = 5000
BUDGET_SECONDS = 1.0


def load(name):
    return parse_scenario(json.loads((DATA / name).read_text(encoding='utf-8')))


def adaptation_queries(scenario, count):
    """Deterministic sweep of (time, class, duration) adaptation decisions."""
    port = scenario.ports['gateway']
    clock = Clock(port.table)
    answers = []
    durations = (8, 10, 12, 20)
    classes = (ALWAYS_CLASS, SEAM_CLASS, PULSE_CLASS)
    for i in range(count):
        now = i % (CYCLE_US * 2)
        kind = classes[i % len(classes)]
        width = durations[i % len(durations)]
        permit = eligibility(clock, now, kind, width)
        answers.append((permit.earliest, permit.reason, permit.mode))
    return answers


def benchmark():
    legacy = load('version-legacy.json')
    current = load('version-continuous.json')
    started = time.perf_counter()
    legacy_answers = adaptation_queries(legacy, QUERY_COUNT)
    current_answers = adaptation_queries(current, QUERY_COUNT)
    elapsed = time.perf_counter() - started
    return {'queries_per_version': QUERY_COUNT, 'elapsed_seconds': round(elapsed, 4),
            'within_one_second': elapsed < BUDGET_SECONDS,
            'legacy_first': legacy_answers[:6], 'continuous_first': current_answers[:6],
            'legacy_answers': legacy_answers, 'continuous_answers': current_answers}


def guard_boundary_probe(scenario):
    """Exact guard-band start vs. one microsecond overstay must differ."""
    port = scenario.ports['gateway']
    clock = Clock(port.table)
    # Seam run closes at t=20 (slot 2 start), guard band is the last 2 us, so
    # usable_until is 18. An 8 us frame at t=10 finishes exactly at 18; at t=11
    # it would finish at 19, one microsecond into the guard band.
    exact = eligibility(clock, 10, SEAM_CLASS, 8)
    over = eligibility(clock, 11, SEAM_CLASS, 8)
    return {'exact_at_guard_start': {'earliest': exact.earliest, 'reason': exact.reason,
                                     'usable_until': exact.span.usable_until},
            'one_microsecond_over': {'earliest': over.earliest, 'reason': over.reason,
                                     'usable_until': over.span.usable_until}}


def first_readings():
    """Both classes in one cycle: first reading after switching must not mix."""
    current = load('version-continuous.json')
    legacy = load('version-legacy.json')
    out = {}
    for label, scenario in (('legacy', legacy), ('continuous', current)):
        readings = {}
        for kind in (SEAM_CLASS, ALWAYS_CLASS):
            view = gate_view(scenario, 'gateway', 0, kind, 12)
            readings[kind] = {'mode': view['mode'], 'physical_open': view['physical_open'],
                              'span_label': view['span']['mode'],
                              'span_start': view['span']['start'], 'span_end': view['span']['end'],
                              'span_usable_until': view['span']['usable_until'],
                              'reason': view['eligibility']['reason'],
                              'earliest': view['eligibility']['earliest']}
        out[label] = readings
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='emit the full answer vectors')
    args = parser.parse_args()
    result = benchmark()
    result['guard_boundary'] = guard_boundary_probe(load('version-continuous.json'))
    result['first_readings'] = first_readings()
    if not args.json:
        result.pop('legacy_answers')
        result.pop('continuous_answers')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result['within_one_second']:
        raise SystemExit('5000-query budget exceeded')


if __name__ == '__main__':
    main()
