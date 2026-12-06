"""Read checked-in public inputs by their stable sample names."""
from pathlib import Path

from wiretide.exchange.codec import decode

ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {'coupled': '错位门窗', 'forked': '分支合流', 'boundary': '周期边界',
           'rival-base': '传播对照 · 基准', 'rival-candidate': '传播对照 · 上游加一微秒',
           'twin-base': '双因竞争 · 复测一基准', 'twin-candidate-full': '双因竞争 · 复测一全证据',
           'twin-base-cut': '双因竞争 · 复测二基准（截止）',
           'twin-candidate-cut': '双因竞争 · 复测二留证（截止）'}


def load_sample(name):
    if name not in SAMPLES:
        raise LookupError('未找到该示例')
    return decode((ROOT / f'{name}.json').read_bytes())
