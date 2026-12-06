"""Assert the continuous-opening invariants required by the gate change."""
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / 'tools'))

from wiretide.gates.clock import Clock
from wiretide.gates.eligibility import eligibility
from wiretide.gates.span import SpanClock
from wiretide.scenario import parse_scenario
from gate_generator import ALWAYS_CLASS, PULSE_CLASS, SEAM_CLASS

DATA = _ROOT / 'tools' / 'data'


def load(name):
    return parse_scenario(json.loads((DATA / name).read_text(encoding='utf-8')))


def check(label, condition, detail=''):
    if not condition:
        raise AssertionError(f'{label} {detail}')
    print(f'ok - {label}')


def main():
    scenario = load('version-continuous.json')
    clock = Clock(scenario.ports['gateway'].table)
    spans = SpanClock(clock)

    # 1. Seam class run crosses the cycle boundary: slots 10/11 join 0/1.
    seam = spans.locate_span(115, SEAM_CLASS)
    check('seam run crosses cycle seam', seam.start == 100 and seam.end == 140 and seam.bounded,
          str((seam.start, seam.end)))
    check('guard band only on last open slot', seam.usable_until == 138 and seam.guard_band == 2,
          str((seam.usable_until, seam.guard_band)))
    check('interior slots carry no guard', all(win.slot.guard == 0 for win in seam.slots[:-1]))

    # 2. Exact guard-band start fits; one extra microsecond must wait a full run.
    exact = eligibility(clock, 10, SEAM_CLASS, 8)
    over = eligibility(clock, 11, SEAM_CLASS, 8)
    check('frame ending exactly at usable_until is eligible',
          exact.earliest == 10 and exact.reason in ('eligible', 'span-cross'))
    check('one microsecond into guard band waits for next run',
          over.earliest == 100 and over.reason == 'span-guard', str((over.earliest, over.reason)))

    # 3. Continuous class may start in one slot and finish across the next one.
    cross = eligibility(clock, 105, SEAM_CLASS, 12)
    check('cross-slot transmission accepted inside a run',
          cross.earliest == 105 and cross.reason == 'span-cross', str((cross.earliest, cross.reason)))

    # 4. Always-open class: no closing boundary in this cycle or the next.
    always_now = spans.locate_span(0, ALWAYS_CLASS)
    always_next = spans.locate_span(120, ALWAYS_CLASS)
    check('always-open span is unbounded', not always_now.bounded and always_now.usable_until is None)
    check('next cycle is still unbounded (no close anywhere)',
          not always_next.bounded and always_next.usable_until is None)
    permit = eligibility(clock, 73, ALWAYS_CLASS, 40)
    check('always-open class can start at any instant',
          permit.earliest == 73 and permit.reason == 'always-open', str((permit.earliest, permit.reason)))

    # 5. Legacy version keeps the strict single-slot judgement for the same class.
    legacy = load('version-legacy.json')
    legacy_clock = Clock(legacy.ports['gateway'].table)
    legacy_seam = eligibility(legacy_clock, 105, SEAM_CLASS, 8)
    check('legacy version still judges per single slot',
          legacy_seam.mode == 'single' and legacy_seam.reason == 'guard'
          and legacy_seam.earliest == 110, str((legacy_seam.reason, legacy_seam.earliest)))
    legacy_oversize = eligibility(legacy_clock, 105, SEAM_CLASS, 12)
    check('legacy oversized frame finds no fitting single slot',
          legacy_oversize.mode == 'single' and legacy_oversize.reason == 'no-fitting-window')
    legacy_always = eligibility(legacy_clock, 70, ALWAYS_CLASS, 8)
    check('legacy always-open geometry still needs a fitting slot',
          legacy_always.mode == 'single' and legacy_always.reason == 'eligible')
    legacy_waits = eligibility(legacy_clock, 73, ALWAYS_CLASS, 8)
    check('legacy waits for next slot even though the class never really closes',
          legacy_waits.mode == 'single' and legacy_waits.earliest == 80
          and legacy_waits.reason == 'guard', str(legacy_waits.earliest))

    # 6. Pulse class stays on the single-slot rule even in the new version.
    pulse_bad = eligibility(clock, 60, PULSE_CLASS, 12)
    check('non-continuous class cannot cross slots', pulse_bad.mode == 'single'
          and pulse_bad.reason == 'no-fitting-window', str(pulse_bad.reason))
    pulse_ok = eligibility(clock, 60, PULSE_CLASS, 8)
    check('fitting pulse frame still eligible per slot',
          pulse_ok.earliest == 60 and pulse_ok.reason == 'eligible')

    # 7. Negative-time locate still works (phase-zero cycle before time zero).
    back = spans.locate_span(-5, SEAM_CLASS)
    check('negative time resolves to the previous cycle seam run',
          back.start == -20 and back.end == 20, str((back.start, back.end)))

    print('\nall continuous-opening invariants hold')


if __name__ == '__main__':
    main()
