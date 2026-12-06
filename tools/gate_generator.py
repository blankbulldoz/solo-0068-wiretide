"""Generate a reproducible 8-class / 12-slot gate table for continuous openings.

The generated table puts three classes into the same cycle so one document
proves every behaviour at once:

* class ``always`` is open in every slot: an always-open class with no closing
  boundary in this cycle or the next one.
* class ``seam`` is open in a run that crosses the cycle seam but closes inside
  every cycle, so the guard band is applied only on the last open slot before
  that closing boundary.
* class ``pulse`` opens inside one cycle only and must wait whenever its single
  physical slot cannot hold the frame (legacy per-slot judgement).
The remaining classes stay closed. All numbers are integers; times are in us.
"""
import argparse
import json
from pathlib import Path

ALWAYS_CLASS = 3
SEAM_CLASS = 5
PULSE_CLASS = 7
SLOT_COUNT = 12
SLOT_US = 10
CYCLE_US = SLOT_COUNT * SLOT_US

# seam run: slots 10, 11 of cycle k continue into slots 0, 1 of cycle k+1 and
# close at the start of slot 2. The closing boundary lives inside each cycle,
# only the open run itself crosses the seam.
SEAM_OPEN = {0, 1, 10, 11}
SEAM_GUARD_SLOT = 1
SEAM_GUARD = 2
PULSE_SLOT = 6
PULSE_GUARD = 1


def build_table(phase=0):
    slots = []
    for index in range(SLOT_COUNT):
        open_classes = [ALWAYS_CLASS]
        guard = 0
        if index in SEAM_OPEN:
            open_classes.append(SEAM_CLASS)
            # Interior slots of the cross-seam run carry no guard band; only the
            # last open slot before the real close protects the transmission.
            guard = SEAM_GUARD if index == SEAM_GUARD_SLOT else 0
        if index == PULSE_SLOT:
            open_classes.append(PULSE_CLASS)
            guard = max(guard, PULSE_GUARD)
        slots.append({'duration': SLOT_US, 'open': open_classes, 'guard': guard})
    return {'phase': phase, 'slots': slots,
            'continuous': [ALWAYS_CLASS, SEAM_CLASS]}


def build_port(port_id='gateway', rate_mbps=100, propagation=0, queue_bytes=64000):
    return {'id': port_id, 'source': 'sender', 'target': 'meter',
            'rate_mbps': rate_mbps, 'propagation': propagation,
            'queues': [{'class': kind, 'bytes': queue_bytes}
                       for kind in (ALWAYS_CLASS, SEAM_CLASS, PULSE_CLASS)],
            'gate': build_table()}


def build_scenario(horizon=CYCLE_US * 4, title='连续开门 · 跨界门表'):
    return {'title': title, 'horizon': horizon, 'ports': [build_port()], 'streams': []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('tools/data/generated-gate.json'),
                        help='write the scenario shell carrying the generated table')
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = build_scenario()
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'out': str(args.out), 'cycle': CYCLE_US, 'slots': SLOT_COUNT,
                      'always_open_class': ALWAYS_CLASS, 'seam_class': SEAM_CLASS,
                      'pulse_class': PULSE_CLASS,
                      'seam_run_slots': sorted(SEAM_OPEN)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
