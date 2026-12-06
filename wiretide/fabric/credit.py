"""Optional integer credit-shaping configuration attached to one port queue."""
from dataclasses import dataclass

from wiretide.contracts import InputError, integer, shape

RATE_MAX = 1_000_000
CREDIT_BOUND = 10**12


@dataclass(frozen=True)
class CreditConfig:
    """Integer credit envelope for one class queue.

    ``gain`` is the accumulation rate (credit units per open microsecond
    while the queue is waiting), ``debit`` the deduction rate while a frame
    of this queue is serializing, and ``lower``/``upper`` the hard envelope
    that must contain the initial zero.
    """

    gain: int
    debit: int
    lower: int
    upper: int


def parse_credit(value):
    shape(value, ('gain', 'debit', 'lower', 'upper'))
    gain = integer(value['gain'], '信用累计增长率', 0, RATE_MAX)
    debit = integer(value['debit'], '信用发送扣减率', 0, RATE_MAX)
    lower = integer(value['lower'], '信用下限', -CREDIT_BOUND, CREDIT_BOUND)
    upper = integer(value['upper'], '信用上限', -CREDIT_BOUND, CREDIT_BOUND)
    if lower > upper:
        raise InputError('信用下限不得大于上限')
    if lower > 0 or upper < 0:
        raise InputError('信用上下限必须包住初始零值（lower ≤ 0 ≤ upper）')
    return CreditConfig(gain=gain, debit=debit, lower=lower, upper=upper)


def credit_description(config):
    return {'gain': config.gain, 'debit': config.debit,
            'lower': config.lower, 'upper': config.upper}
