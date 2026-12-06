"""Read checked-in public inputs by their stable sample names."""
from pathlib import Path

from wiretide.exchange.codec import decode

ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {'coupled': '错位门窗', 'forked': '分支合流', 'boundary': '周期边界',
           'preempt': '帧抢占 · 双跳证明', 'preempt-duty': '连续抢占 · 值班回放'}


def load_sample(name):
    if name not in SAMPLES:
        raise LookupError('未找到该示例')
    return decode((ROOT / f'{name}.json').read_bytes())
