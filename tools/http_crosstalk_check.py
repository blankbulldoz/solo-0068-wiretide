"""Interleave HTTP /api/gate and /api/replay calls for the two table versions.

Runs against the real loopback service so parsing, routing and rendering are
exercised end to end. Alternating versions on every request proves that one
scenario's continuous configuration cannot leak into the other, and that the
sealed legacy recomputation keeps reproducing.
"""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / 'tools'))

from wiretide.web.http import Server
from gate_generator import ALWAYS_CLASS, SEAM_CLASS

DATA = _ROOT / 'tools' / 'data'


def call(port, path, value=None):
    from urllib.request import Request, urlopen
    data = None if value is None else json.dumps(value).encode()
    request = Request(f'http://127.0.0.1:{port}{path}', data=data,
                      headers={'Content-Type': 'application/json'} if data is not None else {})
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def main():
    legacy = json.loads((DATA / 'version-legacy.json').read_text(encoding='utf-8'))
    continuous = json.loads((DATA / 'version-continuous.json').read_text(encoding='utf-8'))
    sealed = json.loads((_ROOT / 'tools' / 'archive' / 'legacy-sealed.json').read_text(encoding='utf-8'))
    with TemporaryDirectory(prefix='wiretide-http-') as folder, Server(0, Path(folder)) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        thread.start()
        port = server.server_port
        try:
            readings = {'legacy': [], 'continuous': []}
            for round_index in range(20):
                version_name = 'legacy' if round_index % 2 == 0 else 'continuous'
                raw = legacy if version_name == 'legacy' else continuous
                for kind in (SEAM_CLASS, ALWAYS_CLASS):
                    view = call(port, '/api/gate',
                                {'scenario': raw, 'port': 'gateway', 'time': 0,
                                 'class': kind, 'duration': 12})
                    readings[version_name].append(
                        (kind, view['mode'], view['eligibility']['reason'],
                         view['eligibility']['earliest'], view['span']['mode']))
                replay = call(port, '/api/replay', raw)
                readings[version_name].append(('totals', json.dumps(replay['totals'], sort_keys=True)))
            verify = call(port, '/api/verify', sealed)
            # Re-seal through the service and confirm identical checksum.
            reseal = call(port, '/api/seal', legacy)
        finally:
            server.shutdown()
            thread.join()
    # Determinism: identical (class, ...) readings must repeat every round.
    def stable(items):
        signature = {}
        for item in items:
            key = item[0]
            if key in signature and signature[key] != item:
                return False
            signature[key] = item
        return bool(signature)

    stable_map = {name: stable(readings[name]) for name in readings}
    result = {'stable_per_version': stable_map,
              'legacy_sample': readings['legacy'][:3],
              'continuous_sample': readings['continuous'][:3],
              'sealed_verify_valid': verify['valid'],
              'sealed_checksum_reproduces': reseal['checksum'] == sealed['checksum']}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not all(stable_map.values()) or not result['sealed_verify_valid'] \
            or not result['sealed_checksum_reproduces']:
        raise SystemExit('cross-talk or sealed recomputation mismatch')


if __name__ == '__main__':
    main()
