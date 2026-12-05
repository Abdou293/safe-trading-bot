import itertools
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from conftest import INSTRUMENT, SYMBOL
from tradingbot.backtest.simulator import SimulationSettings
from tradingbot.backtest.walkforward import (
    ParameterSet,
    make_folds,
    overfitting_warnings,
    walk_forward,
)
from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.timeframe import Timeframe
from tradingbot.engine.outputs import SignalCandidate

D = Decimal
HOUR = SeriesKey(SYMBOL, Timeframe.H1)
BEGIN = datetime(2025, 1, 1, tzinfo=UTC)
END = datetime(2025, 5, 1, tzinfo=UTC)


def market(flip=END):
    """Rises until ``flip``, then falls: 0.5 per hour."""
    candles, price, moment = [], D(1000), BEGIN
    while moment < END:
        step = D("0.5") if moment < flip else D("-0.5")
        close = price + step
        candles.append(
            Candle(HOUR, moment, price, max(price, close), min(price, close), close, D(1))
        )
        price, moment = close, moment + timedelta(hours=1)
    return candles


def daily_signals(candles, direction):
    sign = direction.sign
    return [
        SignalCandidate(
            "s",
            HOUR,
            c.close_time,
            TradeIdea(direction, c.close, c.close - sign * 5, (c.close + sign * 5,), 3, "test"),
        )
        for c in candles[::24]
    ]


def forward(candles, min_trades=10):
    sets = [
        ParameterSet({"side": side.value}, daily_signals(candles, side))
        for side in (Direction.SHORT, Direction.LONG)
    ]
    folds = make_folds(BEGIN, END, 2, 1)
    return walk_forward(
        sets, 0, candles, INSTRUMENT, SimulationSettings(), folds, min_trades=min_trades
    )


def test_folds_never_overlap_train_and_test():
    folds = make_folds(BEGIN, datetime(2026, 1, 1, tzinfo=UTC), 6, 2)
    assert len(folds) == 3
    assert all(f.train_start < f.train_end < f.test_end for f in folds)
    assert all(a.test_end == b.train_end for a, b in itertools.pairwise(folds))


def test_parameters_are_chosen_on_training_data_only():
    # The market turns exactly where the first test period starts.
    result = forward(market(flip=datetime(2025, 3, 1, tzinfo=UTC)))
    first = result.folds[0]
    assert first.params == {"side": "long"}  # looked right in training
    assert first.test.average_r < 0  # and failed afterwards
    assert result.folds[1].fold.train_start == datetime(2025, 2, 1, tzinfo=UTC)


def test_steady_market_has_no_overfitting_warning_and_account_carries_over():
    result = forward(market())
    assert result.out_of_sample.average_r > 0
    assert not any("OVERFITTING" in w for w in result.warnings)
    assert result.out_of_sample.trades == sum(f.test.trades for f in result.folds)
    assert result.out_of_sample.net_pnl > max(f.test.net_pnl for f in result.folds)


def test_default_is_used_when_no_set_has_enough_trades():
    result = forward(market(), min_trades=1000)
    assert [f.selected for f in result.folds] == [False, False]
    assert all(f.params == {"side": "short"} for f in result.folds)
    assert any("INSUFFICIENT SAMPLE" in w for w in result.warnings)
    assert any("default set was used" in w for w in result.warnings)


@pytest.mark.parametrize(
    ("inside", "outside", "expected"),
    [
        (0.3, -0.1, "profitable in sample, losing out of sample"),
        (0.4, 0.1, "less than half"),
        (-0.2, -0.3, "NO EDGE"),
    ],
)
def test_warnings(inside, outside, expected):
    assert expected in overfitting_warnings(inside, outside, 100, 30)[0]
