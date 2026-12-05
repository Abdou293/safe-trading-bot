"""Signal identity and following a signal in the market."""

from collections import Counter
from datetime import timedelta
from decimal import Decimal

from conftest import INSTRUMENT, SERIES, START
from helpers import SIGNAL_TIME, d, minute, signal
from tradingbot.backtest.signals import candidates, generate_outputs
from tradingbot.backtest.simulator import SimulationSettings, simulate
from tradingbot.data.simulated import SimulatedAdapter, generate_candles
from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.ideas import Direction
from tradingbot.domain.timeframe import Timeframe
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.signals.models import SignalStatus, signal_id
from tradingbot.signals.tracker import FollowUpKind, advance
from tradingbot.strategies.registry import create_strategy

LATENCY = timedelta(seconds=60)


def follow(item, *events):
    found = []
    for event in events:
        item, new = advance(item, event.candle, LATENCY)
        found.extend(new)
    return item, found


def test_equal_inputs_give_equal_ids_and_any_difference_changes_them():
    base = ("binance", "s", SERIES, SIGNAL_TIME, Direction.LONG)
    other_series = SeriesKey(SERIES.symbol, Timeframe.H1)
    variants = [
        ("bybit", *base[1:]),
        (base[0], "t", *base[2:]),
        (*base[:2], other_series, *base[3:]),
        (*base[:3], SIGNAL_TIME + timedelta(minutes=5), base[4]),
        (*base[:4], Direction.SHORT),
    ]
    assert signal_id(*base) == signal_id(*base)
    assert len({signal_id(*v) for v in [base, *variants]}) == 6


def test_entry_waits_for_the_latency():
    item, found = follow(signal(), minute(0, 98))
    assert item.status is SignalStatus.PENDING and not found


def test_stop_wins_over_a_target_in_the_same_candle():
    item, found = follow(signal(), minute(1, 100, high=d(103), low=d(98)))
    assert (item.status, item.outcome) == (SignalStatus.CLOSED, "stop")
    assert [f.kind for f in found] == [FollowUpKind.STOP]


def test_targets_are_reported_one_by_one_and_a_touch_is_not_enough():
    item, found = follow(signal(), minute(1, 100), minute(2, 100.5, high=d(101)))
    assert item.status is SignalStatus.OPEN and not found
    item, found = follow(item, minute(3, 101, high=d("101.1")))
    assert [(f.number, f.final) for f in found] == [(1, False)]
    item, found = follow(item, minute(4, 102, high=d(103)))
    assert [(f.number, f.final) for f in found] == [(2, True)]
    assert (item.status, item.outcome) == (SignalStatus.CLOSED, "targets")


def test_price_already_past_the_stop_or_target_expires_the_signal():
    for open_, reason in ((98.5, "price-past-stop"), (101.5, "price-past-target")):
        item, found = follow(signal(), minute(1, open_))
        assert (item.status, item.outcome) == (SignalStatus.EXPIRED, reason)
        assert found[0].kind is FollowUpKind.EXPIRED


def test_no_data_inside_the_entry_window_expires_the_signal():
    item, _ = follow(signal(), minute(20, 100))
    assert (item.status, item.outcome) == (SignalStatus.EXPIRED, "no-data")


def test_a_candle_is_applied_once():
    item, _ = follow(signal(), minute(1, 100), minute(2, 101, high=d("101.1")))
    again, found = follow(item, minute(2, 101, high=d("101.1")), minute(1, 100, low=d(90)))
    assert again == item and not found


def test_tracking_agrees_with_the_backtest_simulator():
    """Same candles and rules: the market outcome must equal the simulated exit."""
    series = SeriesKey(SERIES.symbol, Timeframe.M5)
    fine = generate_candles(SeriesKey(series.symbol, Timeframe.M1), INSTRUMENT, START, 20_000)
    coarse = []
    for index in range(0, len(fine), 5):
        chunk = fine[index : index + 5]
        coarse.append(
            type(fine[0])(
                series,
                chunk[0].open_time,
                chunk[0].open,
                max(c.high for c in chunk),
                min(c.low for c in chunk),
                chunk[-1].close,
                sum((c.volume for c in chunk), Decimal(0)),
            )
        )
    strategy = create_strategy("sma_crossover", {"fast": 5, "slow": 20}, 5)
    engine = Engine([StrategyBinding(strategy, INSTRUMENT, series)])
    found = candidates(generate_outputs(SimulatedAdapter({series: coarse}), engine))
    assert len(found) > 20

    outcomes = Counter()
    for candidate in found:
        idea = candidate.idea
        item = signal(
            candidate.candle_close_time, entry=idea.entry, stop=idea.stop, targets=idea.targets
        )
        item = type(item)(**{**vars(item), "direction": idea.direction})
        later = [c for c in fine if c.open_time >= candidate.candle_close_time]
        for c in later:
            item, _ = advance(item, c, LATENCY)
            if not item.active:
                break
        result = simulate(
            [candidate],
            fine,
            INSTRUMENT,
            SimulationSettings(latency=LATENCY),
            start=START,
            end=fine[-1].close_time,
        )
        if result.skipped:
            assert item.status is not SignalStatus.CLOSED
            assert result.skipped[0].reason in (item.outcome, "no-data")
        elif result.trades[0].exit_reason == "end-of-data":
            assert item.active
        else:
            assert (item.outcome or "").startswith(result.trades[0].exit_reason)
        outcomes[item.outcome] += 1
    assert outcomes["stop"] and outcomes["targets"]
