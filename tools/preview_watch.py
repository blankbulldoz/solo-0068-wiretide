"""Rebuild both versions on every edit and preview the 5000-query adaptation.

Watches the gate generator, version builder and the gate package once per
second. Whenever a watched file changes it rebuilds the two versions, runs
5000 adaptation queries per version and reports whether the run stayed inside
one second, alongside the first reading of each class so a version switch is
visible immediately.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
WATCHED = [
    _ROOT / 'tools' / 'gate_generator.py',
    _ROOT / 'tools' / 'version_builder.py',
    _ROOT / 'tools' / 'adaptation_benchmark.py',
    *sorted((_ROOT / 'wiretide' / 'gates').glob('*.py')),
]


def run(script):
    return subprocess.run([sys.executable, '-I', str(_ROOT / 'tools' / script)],
                          cwd=_ROOT, capture_output=True, text=True, check=False)


def snapshot():
    return {path: path.stat().st_mtime for path in WATCHED if path.exists()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='run a single preview cycle and exit')
    parser.add_argument('--interval', type=float, default=1.0)
    args = parser.parse_args()
    seen = {}
    while True:
        current = snapshot()
        if current != seen:
            stamp = time.strftime('%H:%M:%S')
            build = run('version_builder.py')
            if build.returncode != 0:
                print(f'[{stamp}] 版本构建失败：{build.stderr.strip()}', flush=True)
            else:
                bench = run('adaptation_benchmark.py')
                if bench.returncode != 0:
                    print(f'[{stamp}] 适配查询失败：{bench.stderr.strip()}', flush=True)
                else:
                    import json
                    data = json.loads(bench.stdout)
                    readings = data['first_readings']['continuous']
                    seam = readings['5']
                    always = readings['3']
                    print(f'[{stamp}] 两版各 {data["queries_per_version"]} 查询，'
                          f'耗时 {data["elapsed_seconds"]} s，1 秒内：{data["within_one_second"]}',
                          flush=True)
                    print(f'        接缝类首读 mode={seam["mode"]} reason={seam["reason"]} '
                          f'earliest={seam["earliest"]}；常开类首读 reason={always["reason"]}',
                          flush=True)
            seen = current
        if args.once:
            return
        time.sleep(args.interval)


if __name__ == '__main__':
    main()
