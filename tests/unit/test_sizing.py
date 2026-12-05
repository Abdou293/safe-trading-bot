from decimal import Decimal

import pytest

from conftest import INSTRUMENT
from tradingbot.risk.sizing import SizingMode, SizingSettings, position_size

D = Decimal


def test_risk_percent_size_is_based_on_the_distance_to_the_stop():
    result = position_size(D(100), D(95), D(10_000), INSTRUMENT, SizingSettings())
    assert (result.qty, result.capped, result.rejection) == (D(20), False, None)


def test_size_is_rounded_down_to_the_quantity_step():
    result = position_size(D(100), D(93), D(10_000), INSTRUMENT, SizingSettings())
    assert result.qty == D("14.285")


def test_tight_stop_is_capped_by_leverage():
    result = position_size(D(100), D("99.9"), D(10_000), INSTRUMENT, SizingSettings())
    assert (result.qty, result.capped) == (D(300), True)


@pytest.mark.parametrize(
    ("equity", "stop", "reason"),
    [
        (D("0.001"), D(50), "below-min-quantity"),
        (D(40), D(95), "below-min-notional"),
        (D(0), D(95), "no-equity"),
    ],
)
def test_sizes_below_exchange_minimums_are_rejected(equity, stop, reason):
    assert position_size(D(100), stop, equity, INSTRUMENT, SizingSettings()).rejection == reason


def test_fixed_size():
    settings = SizingSettings(SizingMode.FIXED, fixed_qty=D("1.2345"))
    assert position_size(D(100), D(95), D(10_000), INSTRUMENT, settings).qty == D("1.234")


@pytest.mark.parametrize(
    "kwargs",
    [{"risk_percent": D(0)}, {"mode": SizingMode.FIXED}, {"max_leverage": D(0)}],
)
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        SizingSettings(**kwargs)
