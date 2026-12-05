from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from conftest import INSTRUMENT, SERIES, candle
from tradingbot.backtest.metrics import summarise
from tradingbot.backtest.plan import Criteria, load_plan
from tradingbot.backtest.report import failures
from tradingbot.domain.ideas import Direction
from tradingbot.strategies.base import CandleWindow
from tradingbot.strategies.registry import create_strategy

ROOT = Path(__file__).parents[2]


def window(closes):
    return CandleWindow(SERIES, tuple(candle(i, c) for i, c in enumerate(closes)))


def idea(name, params, closes):
    return create_strategy(name, params).on_candle(window(closes), INSTRUMENT)


@pytest.mark.parametrize(("last", "direction"), [(110, Direction.LONG), (90, Direction.SHORT)])
def test_donchian_signals_a_breakout(last, direction):
    found = idea("donchian_breakout", {"channel_period": 5}, [100] * 20 + [last])
    assert found.direction is direction
    assert abs(found.targets[0] - found.entry) >= 2 * abs(found.entry - found.stop) - 1


def test_donchian_needs_more_than_the_channel_edge():
    # The channel high of flat candles at 100 is 101: closing on it is not a breakout.
    assert idea("donchian_breakout", {"channel_period": 5}, [100] * 20 + [101]) is None


def test_donchian_signals_only_the_first_breakout_candle():
    assert idea("donchian_breakout", {"channel_period": 5}, [100] * 20 + [110, 120]) is None


PULLBACK = {"pullback_period": 3, "trend_period": 20}


def test_trend_pullback_follows_the_long_trend():
    rising = [100 + 2 * i for i in range(40)]
    found = idea("trend_pullback", PULLBACK, [*rising, 170, 182])
    assert found.direction is Direction.LONG
    falling = [300 - 2 * i for i in range(40)]
    found = idea("trend_pullback", PULLBACK, [*falling, 230, 218])
    assert found.direction is Direction.SHORT


def test_trend_pullback_is_silent_without_a_pullback():
    assert idea("trend_pullback", PULLBACK, [100 + 2 * i for i in range(42)]) is None


def test_trend_pullback_rejects_inverted_periods():
    with pytest.raises(ValueError, match="shorter"):
        create_strategy("trend_pullback", {"pullback_period": 50, "trend_period": 20})


def test_research_plans_load_and_holdout_matches_development_defaults():
    dev = load_plan(ROOT / "config/research-dev.yaml")
    holdout = load_plan(ROOT / "config/research-holdout.yaml")
    assert holdout.end == dev.start  # the two samples never overlap
    defaults = {s.name: s.params for s in dev.strategies}
    assert {s.name: s.params for s in holdout.strategies} == defaults
    assert all(len(s.parameter_sets()) == 1 for s in holdout.strategies)


def test_pass_criteria():
    empty = summarise([], Decimal(1), Decimal(1), [], 0.0, 0, 0)
    good = replace(empty, trades=120, net_pnl=500, max_drawdown_pct=10)
    criteria = Criteria(sample="default-parameters", max_drawdown_pct=25, min_trades=100)
    assert failures(good, criteria) == []
    assert len(failures(replace(good, net_pnl=0), criteria)) == 1
    assert len(failures(replace(good, max_drawdown_pct=25), criteria)) == 1
    assert len(failures(replace(good, trades=99), criteria)) == 1
