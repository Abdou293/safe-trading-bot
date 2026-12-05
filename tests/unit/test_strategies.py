from datetime import UTC, datetime, timedelta
from decimal import Decimal

import numpy as np
import pytest

from conftest import INSTRUMENT, SERIES, candle
from tradingbot.domain.ideas import Direction
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.base import CandleWindow
from tradingbot.strategies.indicators import atr, ema, rsi, sma
from tradingbot.strategies.registry import create_strategy


def window_of(closes):
    return CandleWindow(SERIES, tuple(candle(i, c) for i, c in enumerate(closes)))


def test_sma_and_ema_values():
    values = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    np.testing.assert_allclose(sma(values, 3), [np.nan, np.nan, 2, 3, 4])
    np.testing.assert_allclose(ema(values, 3), [np.nan, np.nan, 2, 3, 4])


def test_rsi_wilder_values():
    result = rsi(np.array([10.0, 11.0, 10.0, 12.0]), 2)
    # seed: gain 0.5, loss 0.5 -> 50; next: gain 1.25, loss 0.25 -> 83.33
    np.testing.assert_allclose(result[2:], [50.0, 100 * 1.25 / 1.5])


def test_rsi_extremes():
    assert rsi(np.arange(1.0, 20.0), 14)[-1] == 100.0
    assert rsi(np.full(20, 5.0), 14)[-1] == 50.0


def test_atr_uses_the_previous_close():
    highs, lows = np.array([10.0, 15.0, 16.0]), np.array([9.0, 14.0, 15.0])
    closes = np.array([9.5, 14.5, 15.5])
    assert atr(highs, lows, closes, 2)[-1] == pytest.approx((5.5 + 1.5) / 2)


@pytest.mark.parametrize("name", ["rsi_mean_reversion", "sma_crossover"])
def test_warm_up_window_scales_with_the_longest_period(name):
    strategy = create_strategy(name, warmup_multiplier=7)
    longest = 50 if name == "sma_crossover" else 14
    assert strategy.window_bars(Timeframe.M15) == longest * 7


def test_warm_up_multiplier_has_a_floor():
    with pytest.raises(ValueError, match="at least 5"):
        create_strategy("sma_crossover", warmup_multiplier=4)


def test_rsi_converges_within_the_default_window():
    closes = 100 + np.cumsum(np.random.default_rng(3).normal(0, 1, 2000))
    window = create_strategy("rsi_mean_reversion").window_bars(Timeframe.M15)
    assert rsi(closes[-window:], 14)[-1] == pytest.approx(rsi(closes, 14)[-1], abs=0.01)


@pytest.mark.parametrize(
    ("last", "direction"), [(130, Direction.LONG), (70, Direction.SHORT)], ids=["up", "down"]
)
def test_sma_crossover(last, direction):
    strategy = create_strategy("sma_crossover", {"fast": 2, "slow": 4, "atr_period": 3})
    idea = strategy.on_candle(window_of([100] * 10 + [last]), INSTRUMENT)
    assert idea.direction is direction
    assert idea.entry == last
    assert (idea.entry - idea.stop) * direction.sign > 0
    risk = abs(idea.entry - idea.stop)
    assert abs(idea.targets[1] - idea.entry) <= 2 * risk
    assert all(level % INSTRUMENT.tick_size == 0 for level in (idea.stop, *idea.targets))


def test_sma_crossover_is_silent_without_a_cross():
    strategy = create_strategy("sma_crossover", {"fast": 2, "slow": 4, "atr_period": 3})
    assert strategy.on_candle(window_of([100] * 12), INSTRUMENT) is None


def test_direction_can_be_disabled():
    params = {"fast": 2, "slow": 4, "atr_period": 3, "allow_short": False}
    strategy = create_strategy("sma_crossover", params)
    assert strategy.on_candle(window_of([100] * 10 + [70]), INSTRUMENT) is None


def test_rsi_signals_on_recovery_from_oversold():
    strategy = create_strategy("rsi_mean_reversion", {"period": 3, "atr_period": 3})
    falling = [100, 98, 96, 94, 92, 90]
    assert strategy.on_candle(window_of(falling), INSTRUMENT) is None
    assert strategy.on_candle(window_of([*falling, 95]), INSTRUMENT).direction is Direction.LONG


@pytest.mark.parametrize(
    "params", [{"fast": 50, "slow": 20}, {"typo": 1}, {"reward_multiples": []}]
)
def test_invalid_parameters_are_rejected(params):
    with pytest.raises(ValueError):
        create_strategy("sma_crossover", params)


# --- opening range breakout --------------------------------------------------------------

NEW_YORK = {
    "session_start": "09:30",
    "timezone": "America/New_York",
    "range_minutes": 15,
    "trade_window_minutes": 60,
}


def session(start, closes):
    return CandleWindow(SERIES, tuple(candle(i, c, start=start) for i, c in enumerate(closes)))


@pytest.mark.parametrize(
    ("day", "utc_open"),
    [
        ((2026, 3, 6), (14, 30)),  # Friday before spring forward (EST)
        ((2026, 3, 8), (13, 30)),  # the spring-forward day itself (EDT)
        ((2026, 3, 9), (13, 30)),
        ((2026, 10, 30), (13, 30)),  # Friday before falling back (EDT)
        ((2026, 11, 1), (14, 30)),  # the fall-back day itself (EST)
    ],
)
def test_new_york_open_follows_daylight_saving(day, utc_open):
    strategy = create_strategy("opening_range_breakout", NEW_YORK)
    opening = datetime(*day, *utc_open, tzinfo=UTC)
    assert strategy.session_open(opening) == opening
    assert strategy.session_open(opening - timedelta(minutes=5)) is None


@pytest.mark.parametrize("opening", [(2026, 3, 8, 13, 30), (2026, 11, 1, 14, 30)])
def test_breakout_works_on_a_transition_day(opening):
    strategy = create_strategy("opening_range_breakout", NEW_YORK)
    start = datetime(*opening, tzinfo=UTC)
    idea = strategy.on_candle(session(start, [100, 102, 101, 110]), INSTRUMENT)
    assert (idea.direction, idea.entry, idea.stop) == (Direction.LONG, 110, 99)
    assert idea.targets == (Decimal(121), Decimal(132))


def test_only_the_first_breakout_of_a_session_counts():
    strategy = create_strategy("opening_range_breakout", NEW_YORK)
    start = datetime(2026, 3, 9, 13, 30, tzinfo=UTC)
    assert strategy.on_candle(session(start, [100, 102, 101, 110, 100, 112]), INSTRUMENT) is None


def test_incomplete_opening_range_gives_no_signal():
    strategy = create_strategy("opening_range_breakout", NEW_YORK)
    start = datetime(2026, 3, 9, 13, 30, tzinfo=UTC)
    full = session(start, [100, 102, 101, 110])
    assert strategy.on_candle(CandleWindow(SERIES, full.candles[1:]), INSTRUMENT) is None


def test_session_crossing_midnight():
    params = {"session_start": "23:30", "range_minutes": 30, "trade_window_minutes": 60}
    strategy = create_strategy("opening_range_breakout", params)
    assert strategy.session_open(datetime(2026, 3, 3, 0, 15, tzinfo=UTC)) == datetime(
        2026, 3, 2, 23, 30, tzinfo=UTC
    )


@pytest.mark.parametrize(
    ("params", "timeframe"),
    [({"range_minutes": 20}, Timeframe.M15), ({"session_start": "09:10"}, Timeframe.M15)],
)
def test_range_must_fit_the_timeframe(params, timeframe):
    with pytest.raises(ValueError):
        create_strategy("opening_range_breakout", params).window_bars(timeframe)


def test_unknown_time_zone_is_rejected():
    with pytest.raises(ValueError, match="time zone"):
        create_strategy("opening_range_breakout", {"timezone": "Mars/Olympus"})
