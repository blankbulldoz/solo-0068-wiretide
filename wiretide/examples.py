"""Read checked-in public inputs by their stable sample names."""
from pathlib import Path

from wiretide.exchange.codec import decode

ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {'coupled': '错位门窗', 'forked': '分支合流', 'boundary': '周期边界',
           'protected': '双发保护 · 滑窗回绕', 'ambiguous': '双发保护 · 复用歧义'}


def load_sample(name):
    if name not in SAMPLES:
        raise LookupError('未找到该示例')
    return decode((ROOT / f'{name}.json').read_bytes())
