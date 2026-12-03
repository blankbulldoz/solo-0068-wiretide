"""Bounds and value checks shared by input and verification entry points."""
import re

MAX_TIME = 2_000_000
MAX_FRAMES = 320
MAX_COST = 1_200_000
MAX_BODY = 5 * 1024 * 1024
IDENTIFIER = re.compile(r'[a-z][a-z0-9-]{0,31}\Z')


class InputError(ValueError):
    """A request violates the public engineering input contract."""


def shape(value, required, optional=()):
    if not isinstance(value, dict):
        raise InputError('应提供 JSON 对象')
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if missing or extra:
        raise InputError(f'字段不符（缺少 {sorted(missing)}，未知 {sorted(extra)}）')
    return value


def sequence(value, label, minimum, maximum):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise InputError(f'{label} 应包含 {minimum} 至 {maximum} 项')
    return value


def integer(value, label, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise InputError(f'{label} 应为 {minimum} 至 {maximum} 的整数')
    return value


def identifier(value, label):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise InputError(f'{label} 应为小写短标识')
    return value


def unique(items, label):
    indexed = {}
    for item in items:
        if item.id in indexed:
            raise InputError(f'{label}重复：{item.id}')
        indexed[item.id] = item
    return indexed
