"""Read checked-in public inputs by their stable sample names."""
from pathlib import Path

from wiretide.exchange.codec import decode

ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {'coupled': '错位门窗', 'forked': '分支合流', 'boundary': '周期边界'}

# Joint-admission envelopes: the same coupled link plus new periodic streams
# and their finite first-offset candidate tables.
ADMISSION_SAMPLES = {
    'coupled': '联合准入 · coupled 扩流（存在可回放偏移组）',
    'blocked': '联合准入 · 候选全部排除（无同时可用组合）',
}


def load_sample(name):
    if name not in SAMPLES:
        raise LookupError('未找到该示例')
    return decode((ROOT / f'{name}.json').read_bytes())


def load_admission_sample(name):
    if name not in ADMISSION_SAMPLES:
        raise LookupError('未找到该联合准入示例')
    return decode((ROOT / f'admission-{name}.json').read_bytes())
