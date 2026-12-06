"""End-to-end replay of both versions plus a sealed-archive recompute check."""
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / 'tools'))

from wiretide.analysis.report import report
from wiretide.exchange.bundle import seal, verify
from wiretide.scenario import parse_scenario

DATA = _ROOT / 'tools' / 'data'
ARCHIVE = _ROOT / 'tools' / 'archive'


def load(name):
    return json.loads((DATA / name).read_text(encoding='utf-8'))


def summarize(raw):
    result = report(parse_scenario(raw))
    rows = []
    for event in result['events']:
        if event['kind'] == 'send':
            rows.append({'frame': event['frame'], 'at': event['at'], 'end': event['end'],
                         'mode': event.get('gate_mode'),
                         'span': None if event.get('gate_span') is None else
                         {'start': event['gate_span']['start'], 'end': event['gate_span']['end'],
                          'usable_until': event['gate_span']['usable_until'],
                          'label': event['gate_span']['mode']}})
        elif event['kind'] == 'enqueue':
            rows.append({'frame': event['frame'], 'at': event['at'], 'kind': 'enqueue',
                         'reason': event['gate_reason'], 'earliest': event['gate_earliest'],
                         'mode': event.get('gate_mode')})
    return result['totals'], rows


def main():
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    legacy_raw = load('version-legacy.json')
    current_raw = load('version-continuous.json')
    output = {}
    for label, raw in (('legacy', legacy_raw), ('continuous', current_raw)):
        totals, rows = summarize(raw)
        output[label] = {'totals': totals, 'events': rows}

    # Seal the legacy version and independently recompute it (frozen reference).
    legacy_result = report(parse_scenario(legacy_raw))
    bundle = seal(legacy_raw, legacy_result)
    check = verify(bundle)
    (ARCHIVE / 'legacy-sealed.json').write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding='utf-8')
    output['sealed_legacy'] = {'checksum': bundle['checksum'], 'verify': check}
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
