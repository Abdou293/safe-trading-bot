from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

import numpy as np
import pytest

from conftest import SERIES, START, candle
from tradingbot.domain.candle import Candle
from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.money import price_from_float, round_to_step, to_decimal, to_float
from tradingbot.domain.timeframe import Timeframe


def test_float_conversion_keeps_the_written_value():
    assert to_decimal(0.1) == Decimal("0.1")
    assert to_decimal(np.float64(63123.45)) == Decimal("63123.45")
    assert to_float(Decimal("2.5")) == 2.5


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "NaN"])
def test_non_finite_numbers_are_rejected(bad):
    with pytest.raises(ValueError):
        to_decimal(bad)


def test_rounding_to_tick_and_step():
    assert round_to_step(Decimal("100.17"), Decimal("0.1"), ROUND_FLOOR) == Decimal("100.1")
    assert round_to_step(Decimal("100.11"), Decimal("0.1"), ROUND_CEILING) == Decimal("100.2")
    assert round_to_step(Decimal("101.3"), Decimal("0.25")) == Decimal("101.25")
    assert price_from_float(np.float64(0.1 + 0.2), Decimal("0.1")) == Decimal("0.3")


def test_candle_rejects_inconsistent_data():
    with pytest.raises(ValueError, match="OHLC"):
        candle(0, 100, high=99)
    with pytest.raises(ValueError, match="aligned"):
        Candle(SERIES, START.replace(minute=2), *[Decimal(1)] * 4, Decimal(0))
    with pytest.raises(ValueError, match="UTC"):
        Candle(SERIES, datetime(2026, 3, 2), *[Decimal(1)] * 4, Decimal(0))  # noqa: DTZ001


def test_timeframe_floor():
    moment = datetime(2026, 3, 2, 13, 47, 31, tzinfo=UTC)
    assert Timeframe.M15.floor(moment) == moment.replace(minute=45, second=0)
    assert Timeframe.H4.floor(moment) == moment.replace(hour=12, minute=0, second=0)


@pytest.mark.parametrize(
    ("direction", "stop", "target"),
    [(Direction.LONG, 101, 110), (Direction.LONG, 90, 99), (Direction.SHORT, 90, 80)],
)
def test_idea_rejects_levels_on_the_wrong_side(direction, stop, target):
    with pytest.raises(ValueError):
        TradeIdea(direction, Decimal(100), Decimal(stop), (Decimal(target),), 1, "bad")
