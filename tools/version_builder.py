"""Derive the sealed legacy version and the continuous-opening version.

Both versions share the same physical 8-class / 12-slot table. The legacy
version drops the optional ``continuous`` list, so every class keeps the
original single-slot judgement; the new version opts the always-open class and
the seam-crossing class into continuous openings.
"""
import json
import sys
from copy import deepcopy
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / 'tools'))

from gate_generator import (ALWAYS_CLASS, PULSE_CLASS, SEAM_CLASS,
                            build_scenario)

DATA = Path(__file__).resolve().parent / 'data'

# 100 Mb/s: 150 B -> 12 us, 100 B -> 8 us, 125 B -> 10 us.
STREAMS = [
    {'id': 'seam-cross', 'class': SEAM_CLASS, 'bytes': 150, 'deadline': 200,
     'path': ['gateway'], 'releases': [110, 126, 127]},
    {'id': 'always-flow', 'class': ALWAYS_CLASS, 'bytes': 150, 'deadline': 200,
     'path': ['gateway'], 'releases': [50, 119, 139]},
    {'id': 'pulse-fit', 'class': PULSE_CLASS, 'bytes': 100, 'deadline': 200,
     'path': ['gateway'], 'releases': [60, 61, 62]},
    {'id': 'pulse-oversize', 'class': PULSE_CLASS, 'bytes': 150, 'deadline': 200,
     'path': ['gateway'], 'releases': [60]},
]


def _write(name, payload):
    target = DATA / name
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return target


def build_versions():
    new = build_scenario(title='连续开门口径 · 新版')
    new['streams'] = deepcopy(STREAMS)
    legacy = deepcopy(new)
    legacy['title'] = '单条目口径 · 封存旧版'
    legacy['ports'][0]['gate'].pop('continuous')
    return _write('version-legacy.json', legacy), _write('version-continuous.json', new)


if __name__ == '__main__':
    legacy, current = build_versions()
    print(json.dumps({'legacy': str(legacy), 'continuous': str(current)}, ensure_ascii=False))
