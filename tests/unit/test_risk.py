"""Every account rule: when it warns and when it blocks."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from conftest import INSTRUMENT, SYMBOL
from helpers import SIGNAL_TIME, account, d, signal
from tradingbot.risk.ledger import Exit, Trade, TradeStatus
from tradingbot.risk.tracker import (
    DAILY,
    DRAWDOWN,
    assess,
    evaluate,
    forget_assumed_locks,
    new_state,
    payout,
)
from tradingbot.signals.models import SignalStatus

NOW = SIGNAL_TIME + timedelta(minutes=30)  # a Monday
DAY = timedelta(days=1)


def done(pnl, at=NOW, name="a"):
    """A trade the user reported, closed with this result."""
    item = signal(at, strategy=name, status=SignalStatus.CLOSED, outcome="targets")
    exits = (Exit(d(1), d(101), d(pnl), at),)
    return Trade("main", item, d(1), at, TradeStatus.CLOSED, d(1), d(100), at, exits)


def reserved(qty=100, *, status=SignalStatus.OPEN, outcome=None, at=SIGNAL_TIME, name="r"):
    closed = NOW if outcome else None
    item = signal(at, strategy=name, status=status, outcome=outcome, closed_at=closed)
    return Trade("main", item, d(qty), at)


def run(config, trades, *, state=None, marks=None, now=NOW):
    return evaluate(config, state or new_state(config), trades, marks or {}, now)


def decide(config, trades=(), *, now=NOW, state=None, new=None):
    state, view, _ = run(config, list(trades), state=state, now=now)
    return assess(config, state, view, new or signal(now), INSTRUMENT, now)


def keys(notices):
    return [n.key.split(":")[0] + ":" + n.key.split(":")[2] for n in notices]


def test_size_follows_the_risk_percent():
    assert decide(account()).qty == d(100)  # 1% of 10,000 over a distance of 1


def test_daily_loss_warns_then_blocks_and_reopens_next_day():
    config = account(daily_loss_limit_percent=5)  # 500
    state, _, notices = run(config, [done(-399)])
    assert not notices and state.daily_lock is None
    state, _, notices = run(config, [done(-400)])
    assert keys(notices) == ["warn:daily"] and state.daily_lock is None
    state, _, notices = run(config, [done(-500)])
    assert keys(notices) == ["limit:daily"] and state.daily_lock.confirmed
    assert decide(config, [done(-500)], state=state).blocks == (DAILY,)
    tomorrow = NOW + DAY
    assert decide(config, [done(-500)], state=state, now=tomorrow).allowed


def test_a_signal_that_could_break_the_daily_limit_is_blocked_not_shrunk():
    config = account(daily_loss_limit_percent=5)
    decision = decide(config, [done(-420)])  # 80 left, the new risk is about 110
    assert decision.blocks == ("would-breach-daily-loss",) and decision.qty == 0


def test_open_reservations_count_against_the_daily_limit():
    config = account(daily_loss_limit_percent="1.5")  # 150; each open trade risks about 110
    assert decide(config).allowed
    assert decide(config, [reserved()]).blocks == ("would-breach-daily-loss",)


@pytest.mark.parametrize("mode", ["static", "trailing-eod", "trailing-intraday"])
def test_drawdown_warns_then_locks_until_reset(mode):
    config = account(max_drawdown={"mode": mode, "limit_percent": 10})  # floor 9,000
    state, _, notices = run(config, [done(-800)])
    assert keys(notices) == ["warn:drawdown"] and state.drawdown_lock is None
    state, _, notices = run(config, [done(-1000)])
    assert keys(notices) == ["limit:drawdown"]
    assert decide(config, [done(-1000)], state=state).blocks == (DRAWDOWN,)
    # Neither a new day nor a recovery lifts it.
    later = [done(-1000), done(900, NOW + DAY, "b")]
    assert decide(config, later, state=state, now=NOW + 2 * DAY).blocks == (DRAWDOWN,)


def test_static_drawdown_ignores_earlier_profit():
    config = account(max_drawdown={"mode": "static", "limit_percent": 10})
    _, view, _ = run(config, [done(2000)])
    assert view.drawdown_floor == d(9000)


def test_intraday_trailing_floor_follows_the_peak_at_once():
    config = account(max_drawdown={"mode": "trailing-intraday", "limit_percent": 10})
    state, view, _ = run(config, [done(600)])
    assert (state.peak, view.drawdown_floor) == (d(10600), d(9600))


def test_end_of_day_trailing_floor_moves_only_when_the_day_ends():
    config = account(max_drawdown={"mode": "trailing-eod", "limit_percent": 10})
    trades = [done(600)]
    state, view, _ = run(config, trades)
    assert view.drawdown_floor == d(9000)
    state, view, _ = run(config, trades, state=state, now=NOW + DAY)
    assert view.drawdown_floor == d(9600)


def test_trailing_floor_can_lock_at_the_initial_balance():
    drawdown = {"mode": "trailing-intraday", "limit_percent": 10, "lock_at_initial": True}
    _, view, _ = run(account(max_drawdown=drawdown), [done(2500)])
    assert view.drawdown_floor == d(10000)


def test_unconfirmed_profit_never_raises_the_peak():
    config = account(max_drawdown={"mode": "trailing-intraday", "limit_percent": 10})
    state, _, _ = run(config, [reserved()], marks={SYMBOL: d(150)})
    assert state.peak == d(10000)


def test_a_signal_that_could_break_the_drawdown_floor_is_blocked():
    config = account(max_drawdown={"limit_percent": 10})
    assert decide(config, [done(-950)]).blocks == ("would-breach-max-drawdown",)


def test_position_size_is_capped():
    decision = decide(account(max_position_notional="2000"))
    assert decision.allowed and decision.capped and decision.qty == d(20)


def test_position_cap_below_the_exchange_minimum_blocks():
    assert decide(account(max_position_notional="50")).blocks == ("max-position-size",)


def test_trades_per_day_warns_then_blocks():
    config = account(max_trades_per_day=5)
    trades = [done(0, name=str(i)) for i in range(5)]
    _, _, notices = run(config, trades[:3])
    assert not notices
    _, _, notices = run(config, trades[:4])
    assert keys(notices) == ["warn:trades"]
    assert decide(config, trades).blocks == ("max-trades-per-day",)
    assert decide(config, trades, now=NOW + DAY).allowed


def test_skipped_and_released_signals_do_not_use_up_trades():
    config = account(max_trades_per_day=1)
    for status in (TradeStatus.SKIPPED, TradeStatus.RELEASED):
        gone = Trade("main", signal(), d(1), SIGNAL_TIME, status)
        assert decide(config, [gone]).allowed


@pytest.mark.parametrize(
    ("when", "allowed"),
    [
        (datetime(2026, 3, 2, 7, 0, tzinfo=UTC), True),  # Monday, window opens
        (datetime(2026, 3, 2, 21, 0, tzinfo=UTC), False),  # end is excluded
        (datetime(2026, 3, 7, 12, 0, tzinfo=UTC), False),  # Saturday
    ],
)
def test_trading_hours(when, allowed):
    hours = {"days": ["mon", "tue", "wed", "thu", "fri"], "windows": ["07:00-21:00"]}
    decision = decide(account(trading_hours=hours), now=when)
    assert decision.allowed is allowed
    if not allowed:
        assert decision.blocks == ("outside-trading-hours",)


def test_trading_window_across_midnight_belongs_to_its_start_day():
    hours = account(trading_hours={"days": ["fri"], "windows": ["22:00-02:00"]}).trading_hours
    assert hours.contains(datetime(2026, 3, 7, 1, 0, tzinfo=UTC))  # Saturday, started Friday
    assert not hours.contains(datetime(2026, 3, 6, 1, 0, tzinfo=UTC))


def test_trading_hours_follow_daylight_saving():
    hours = account(
        trading_hours={"timezone": "America/New_York", "windows": ["09:30-16:00"]}
    ).trading_hours
    assert hours.contains(datetime(2026, 3, 6, 14, 45, tzinfo=UTC))  # winter: 09:45
    assert hours.contains(datetime(2026, 3, 9, 13, 45, tzinfo=UTC))  # summer: 09:45
    assert not hours.contains(datetime(2026, 3, 6, 13, 45, tzinfo=UTC))


def test_trading_day_starts_at_the_reset_time_of_the_account_zone():
    config = account(day_timezone="America/New_York", day_reset="17:00")
    before = config.trading_day(datetime(2026, 3, 2, 21, 59, tzinfo=UTC))  # 16:59
    after = config.trading_day(datetime(2026, 3, 2, 22, 0, tzinfo=UTC))
    assert after - before == DAY


def test_consistency_rule_warns_and_affects_payout_only():
    config = account(consistency_max_day_percent=50, profit_target_percent=8, min_trading_days=2)
    uneven = [done(700, NOW, "a"), done(100, NOW + DAY, "b")]
    state, view, notices = run(config, uneven, now=NOW + DAY)
    assert keys(notices) == ["warn:consistency"]
    assert not payout(config, view).eligible
    assert assess(config, state, view, signal(NOW + DAY), INSTRUMENT, NOW + DAY).allowed

    even = [done(400, NOW, "a"), done(400, NOW + DAY, "b")]
    _, view, _ = run(config, even, now=NOW + DAY)
    result = payout(config, view)
    assert result.eligible and (result.profit, result.target, result.trading_days) == (800, 800, 2)


def test_unreported_stop_counts_as_a_loss_with_fees():
    lost = reserved(status=SignalStatus.CLOSED, outcome="stop")
    _, view, _ = run(account(), [lost])
    assert view.day_pnl == d(-100) - (d(100) + d(99)) * 100 * d("0.0005")
    assert view.confirmed_day_pnl == 0


def test_unreported_target_never_counts_as_profit():
    won = reserved(status=SignalStatus.CLOSED, outcome="targets")
    _, view, _ = run(account(), [won], marks={SYMBOL: d(110)})
    assert view.equity == d(10000) and view.open_risk == 0


def test_unreported_open_trade_counts_losses_only():
    _, down, _ = run(account(), [reserved()], marks={SYMBOL: d("99.5")})
    _, up, _ = run(account(), [reserved()], marks={SYMBOL: d(101)})
    assert (down.equity, up.equity) == (d(9950), d(10000))
    assert down.open_risk < up.open_risk  # part of the risk is already in the equity


def test_a_lock_based_on_assumptions_is_judged_again_after_a_report():
    config = account(daily_loss_limit_percent=1)
    lost = reserved(status=SignalStatus.CLOSED, outcome="stop")
    state, _, notices = run(config, [lost])
    assert not state.daily_lock.confirmed and "assumptions" in notices[0].message
    skipped = Trade("main", lost.signal, lost.planned_qty, SIGNAL_TIME, TradeStatus.SKIPPED)
    state, view, _ = run(config, [skipped], state=forget_assumed_locks(state))
    assert state.daily_lock is None and view.day_pnl == Decimal(0)


def test_a_confirmed_lock_survives_reports():
    config = account(daily_loss_limit_percent=1)
    state, _, _ = run(config, [done(-150)])
    assert forget_assumed_locks(state).daily_lock is not None


def test_late_data_from_an_earlier_day_does_not_lock_today():
    config = account(daily_loss_limit_percent=5)
    state, _, _ = run(config, [], now=NOW + DAY)
    state, _, notices = run(config, [done(-600)], state=state, now=NOW)
    assert state.daily_lock is None and not notices
