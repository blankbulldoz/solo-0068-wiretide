"""Use a stable JSON representation and reject ambiguous request documents."""
import hashlib
import json

from wiretide.contracts import InputError


def encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':'), sort_keys=True, allow_nan=False).encode('ascii')


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def decode(data):
    def object_pairs(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise InputError('JSON 对象包含重复键')
        return obj

    def reject_constant(name):
        raise InputError(f'非法 JSON 数值：{name}')

    try:
        return json.loads(data, object_pairs_hook=object_pairs, parse_constant=reject_constant)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, InputError):
            raise
        raise InputError('无法解析 JSON') from exc
