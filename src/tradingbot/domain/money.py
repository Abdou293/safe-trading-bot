"""The only place where values cross between ``Decimal`` and ``float``.

Prices, sizes and P&L are ``Decimal``. ``float`` exists only inside indicator maths.
"""

import math
from decimal import ROUND_HALF_EVEN, Decimal


def to_decimal(value: Decimal | int | float | str) -> Decimal:
    """Convert to a finite ``Decimal``.

    Floats (including numpy floats) are converted through their shortest decimal
    representation, so ``0.1`` becomes ``Decimal("0.1")``.
    """
    if isinstance(value, bool):
        raise TypeError("a boolean is not a number")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"not a finite number: {value!r}")
        return Decimal(repr(float(value)))
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError(f"not a finite number: {value!r}")
    return result


def to_float(value: Decimal) -> float:
    """Convert to ``float`` for indicator calculations only."""
    return float(value)


def round_to_step(value: Decimal, step: Decimal, rounding: str = ROUND_HALF_EVEN) -> Decimal:
    """Round ``value`` to a whole multiple of ``step`` (tick size or quantity step)."""
    if step <= 0:
        raise ValueError("step must be positive")
    units = (value / step).to_integral_value(rounding=rounding)
    return units * step


def price_from_float(value: float, tick_size: Decimal, rounding: str = ROUND_HALF_EVEN) -> Decimal:
    """Turn an indicator result back into a price on the instrument's tick grid."""
    return round_to_step(to_decimal(float(value)), tick_size, rounding)
