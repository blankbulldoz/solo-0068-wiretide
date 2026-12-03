"""Seal and independently recompute a portable scenario and its report."""
from hmac import compare_digest

from wiretide.analysis.report import report
from wiretide.contracts import InputError, shape
from wiretide.scenario import parse_scenario

from .codec import digest

VERSION = 'wiretide-replay-1'


def seal(raw, result):
    payload = {'version': VERSION, 'scenario': raw, 'result': result}
    return {**payload, 'checksum': digest(payload)}


def verify(bundle):
    shape(bundle, ('version', 'scenario', 'result', 'checksum'))
    if bundle['version'] != VERSION:
        raise InputError('此封存件使用了不支持的模型版本')
    checksum = bundle['checksum']
    if (not isinstance(checksum, str) or len(checksum) != 64 or not checksum.isascii()
            or not compare_digest(checksum, digest({key: value for key, value in bundle.items() if key != 'checksum'}))):
        raise InputError('封存件摘要不吻合')
    expected = seal(bundle['scenario'], report(parse_scenario(bundle['scenario'])))
    if not compare_digest(checksum, expected['checksum']):
        raise InputError('封存件结果与重新回放不一致')
    return {'valid': True, 'checksum': checksum, 'totals': expected['result']['totals']}
