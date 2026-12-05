from datetime import timedelta
from decimal import Decimal

import pytest

from conftest import INSTRUMENT, SERIES, START, SYMBOL, candle
from tradingbot.backtest.funding import FundingSchedule
from tradingbot.backtest.metrics import metrics_of, sharpe_ratio
from tradingbot.backtest.simulator import CostModel, SimulationSettings, execution_delay, simulate
from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.timeframe import Timeframe
from tradingbot.engine.outputs import SignalCandidate
from tradingbot.risk.sizing import SizingSettings

D = Decimal
MINUTE = SeriesKey(SYMBOL, Timeframe.M1)
FREE = SimulationSettings(sizing=SizingSettings(max_leverage=D(100)), costs=CostModel(D(0), D(0)))


def at(minutes):
    return START + timedelta(minutes=minutes)


def signal(minute=5, direction=Direction.LONG, entry=100, stop=95, targets=(105, 110), valid=3):
    idea = TradeIdea(direction, D(entry), D(stop), tuple(map(D, targets)), valid, "test")
    return SignalCandidate("s", SERIES, at(minute), idea)


def bars(*overrides, count=30):
    """Flat 1-minute candles at 100; ``overrides`` are (index, open, high, low, close)."""
    table = {i: (100, 100.5, 99.5, 100) for i in range(count)}
    table.update({o[0]: o[1:] for o in overrides})
    return [
        candle(i, c, series=MINUTE, open_=o, high=h, low=low)
        for i, (o, h, low, c) in sorted(table.items())
    ]


def run(signals, candles, settings=FREE, **kwargs):
    kwargs.setdefault("start", START)
    kwargs.setdefault("end", at(1000))
    return simulate(signals, candles, INSTRUMENT, settings, **kwargs)


def only_trade(result):
    [trade] = result.trades
    return trade


def test_entry_after_the_manual_delay_and_split_targets():
    candles = bars((8, 100, 106, 100, 105), (12, 105, 111, 104, 110))
    trade = only_trade(run([signal()], candles))
    assert (trade.entry_time, trade.entry_price, trade.qty) == (at(6), D(100), D(20))
    assert (trade.exit_reason, trade.exit_price, trade.net_pnl) == ("target", D("107.5"), D(150))
    assert trade.r_multiple == 1.5


@pytest.mark.parametrize(("seconds", "minute"), [(0, 5), (30, 6), (60, 6), (300, 10)])
def test_latency_moves_the_entry(seconds, minute):
    settings = SimulationSettings(latency=timedelta(seconds=seconds))
    assert only_trade(run([signal()], bars(), settings)).entry_time == at(minute)


def test_without_finer_candles_short_delays_mean_next_open():
    five, minute = timedelta(minutes=5), timedelta(minutes=1)
    assert execution_delay(timedelta(seconds=60), five, five) == timedelta(0)
    assert execution_delay(timedelta(seconds=90), minute, five) == timedelta(minutes=2)


def test_stop_wins_when_stop_and_target_share_a_candle():
    trade = only_trade(run([signal()], bars((8, 100, 112, 94, 100))))
    assert (trade.exit_reason, trade.exit_price, trade.net_pnl) == ("stop", D(95), D(-100))


def test_stop_on_the_entry_candle_counts():
    trade = only_trade(run([signal()], bars((6, 100, 101, 94, 96))))
    assert trade.exit_reason == "stop"


def test_gap_through_the_stop_fills_at_the_worse_open():
    trade = only_trade(run([signal()], bars((8, 90, 91, 89, 90))))
    assert (trade.exit_price, trade.net_pnl, trade.r_multiple) == (D(90), D(-200), -2.0)


def test_touching_a_target_is_not_a_fill():
    result = run([signal(targets=(105,))], bars((8, 100, 105, 100, 104)))
    assert only_trade(result).exit_reason == "end-of-data"
    result = run([signal(targets=(105,))], bars((8, 100, 105.1, 100, 104)))
    assert only_trade(result).exit_reason == "target"


@pytest.mark.parametrize(
    ("opening", "reason"), [(94, "price-past-stop"), (105, "price-past-target")]
)
def test_no_entry_when_price_has_already_moved(opening, reason):
    result = run([signal()], bars((6, opening, opening + 1, opening - 1, opening)))
    assert not result.trades
    assert [s.reason for s in result.skipped] == [reason]


def test_signal_expires_when_there_is_no_data_in_time():
    candles = [c for c in bars() if not at(5) <= c.open_time < at(21)]
    assert [s.reason for s in run([signal()], candles).skipped] == ["expired"]


def test_one_position_at_a_time():
    result = run([signal(5), signal(10)], bars())
    assert len(result.trades) == 1
    assert [s.reason for s in result.skipped] == ["position-open"]


def test_short_with_fees_and_slippage():
    settings = SimulationSettings(
        sizing=SizingSettings(max_leverage=D(100)), costs=CostModel(D("0.001"), D("0.01"))
    )
    short = signal(direction=Direction.SHORT, stop=105, targets=(90,))
    trade = only_trade(run([short], bars((8, 100, 100, 89, 90)), settings))
    assert (trade.entry_price, trade.exit_price) == (D(99), D(90))  # sold lower
    assert trade.gross_pnl == D(180)
    assert trade.fees == (D(99) + D(90)) * 20 * D("0.001")
    assert trade.net_pnl == trade.gross_pnl - trade.fees


def test_stop_slippage_works_against_the_trader():
    settings = SimulationSettings(costs=CostModel(D(0), D("0.01")))
    trade = only_trade(run([signal()], bars((8, 100, 100, 94, 96)), settings))
    assert (trade.entry_price, trade.exit_price) == (D(101), D(94))


@pytest.mark.parametrize(
    ("direction", "stop", "target", "always_cost", "paid"),
    [
        (Direction.LONG, 95, 110, False, D(2)),
        (Direction.SHORT, 105, 90, False, D(-2)),
        (Direction.SHORT, 105, 90, True, D(2)),
    ],
)
def test_funding(direction, stop, target, always_cost, paid):
    schedule = FundingSchedule((at(6), at(10)), (D("0.001"),) * 2, always_cost)
    item = signal(direction=direction, stop=stop, targets=(target,))
    trade = only_trade(run([item], bars(), funding=schedule))
    assert trade.funding == paid  # the payment at the entry instant is not charged
    assert trade.net_pnl == -paid


def test_drawdown_is_marked_to_market():
    result = run([signal(targets=(105,))], bars((8, 100, 100, 96, 96), (12, 100, 106, 100, 105)))
    assert only_trade(result).net_pnl > 0
    assert result.max_drawdown == pytest.approx(80 / 10_000)


def test_open_position_is_closed_and_labelled_at_the_end():
    result = run([signal()], bars(), end=at(20))
    trade = only_trade(result)
    assert (trade.exit_reason, trade.exit_time) == ("end-of-data", at(20))


def test_future_candles_cannot_change_a_finished_trade():
    calm = bars((8, 100, 111, 100, 110))
    wild = bars((8, 100, 111, 100, 110), (20, 50, 51, 49, 50))
    assert run([signal()], calm).trades == run([signal()], wild).trades


def test_metrics():
    candles = bars((8, 100, 106, 100, 100), (9, 100, 111, 100, 100), (18, 100, 100, 94, 96))
    result = run([signal(5), signal(15)], candles)
    m = metrics_of(result)
    assert (m.trades, m.win_rate_pct, m.net_pnl) == (2, 50.0, result.final_equity - 10_000)
    assert m.profit_factor == pytest.approx(float(D(150) / -result.trades[1].net_pnl))
    assert m.average_r == pytest.approx((1.5 - 1.0) / 2, abs=0.02)
    assert 0 < m.exposure_pct < 100


def test_metrics_without_trades_are_not_invented():
    m = metrics_of(run([], bars()))
    assert (m.trades, m.win_rate_pct, m.profit_factor, m.average_r, m.sharpe) == (
        0,
        None,
        None,
        None,
        None,
    )
    assert sharpe_ratio(D(100), []) is None
