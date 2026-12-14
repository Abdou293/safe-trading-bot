"""Signals end to end: storage, delivery, restarts, switches and recovery."""

import asyncio
from datetime import timedelta

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from conftest import INSTRUMENT, SERIES, START, SYMBOL, AlwaysLong, candle, event
from helpers import MINUTE, SIGNAL_TIME, Rig, account, d, minute
from tradingbot.app.config import AppConfig
from tradingbot.app.control import ReportError
from tradingbot.app.live import run_live
from tradingbot.data.base import TransientDataError
from tradingbot.domain.events import CandleKind, SourceError
from tradingbot.execution.executor import Executor
from tradingbot.execution.models import Role
from tradingbot.execution.paper import PaperBroker
from tradingbot.persistence.schema import Base
from tradingbot.persistence.store import Store
from tradingbot.risk.ledger import TradeStatus
from tradingbot.signals.models import SignalStatus
from tradingbot.signals.outbox import Dispatcher, MessageStatus, NotDelivered
from tradingbot.strategies.registry import STRATEGIES

NOW = SIGNAL_TIME + timedelta(seconds=2)


class Sender:
    def __init__(self, *failures):
        self.failures = list(failures)
        self.sent: list[str] = []

    async def send(self, message):
        if self.failures:
            failure = self.failures.pop(0)
            if failure:
                raise failure
        self.sent.append(message.text)


def flush(rig, sender, now=NOW):
    return asyncio.run(Dispatcher(rig.store, sender).flush(now))


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path / "bot.db")


def test_migrations_match_the_models(tmp_path):
    store = Store.sqlite(tmp_path / "bot.db")
    with store.db_engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


def test_a_signal_is_stored_reserved_journalled_and_queued(rig):
    rig.first_signal()
    [stored] = rig.read(lambda tx: tx.signals())
    [trade] = rig.read(lambda tx: tx.trades())
    assert trade.status is TradeStatus.RESERVED and trade.planned_qty == d(100)
    [message] = rig.messages("signal:")
    for text in (stored.id, "Entry (reference): 100", "Stop: 99", "size: 100", "financial advice"):
        assert text in message.text
    assert [e.action for e in rig.journal("signal")] == ["signal"]
    assert [e.reason for e in rig.journal("suppressed")] == ["warm-up", "warm-up"]


def test_signal_is_never_sent_twice_across_restarts(rig):
    rig.first_signal()
    sender = Sender()
    assert flush(rig, sender) == 1
    rig.restart()
    rig.first_signal()  # the same candles again
    assert flush(rig, sender) == 0
    assert len(sender.sent) == 1 and len(rig.read(lambda tx: tx.signals())) == 1


def test_changed_parameters_do_not_resend_the_same_candle(tmp_path):
    class Wider(AlwaysLong):
        def on_candle(self, window, instrument):
            idea = super().on_candle(window, instrument)
            return type(idea)(idea.direction, idea.entry, idea.entry - 2, idea.targets, 3, "new")

    rig = Rig(tmp_path / "bot.db")
    rig.first_signal()
    rig.strategy = Wider
    rig.restart()
    rig.first_signal()
    assert len(rig.messages("signal:")) == 1


def test_crash_while_sending_is_never_resent_and_the_user_is_alerted(rig):
    rig.first_signal()
    [message] = rig.messages("signal:")
    with rig.store.transaction() as tx:  # the process died after marking, before confirming
        tx.set_message_status(message.key, MessageStatus.SENDING, NOW)
    rig.restart()
    sender = Sender()
    assert Dispatcher(rig.store, sender).recover(NOW) == 1
    flush(rig, sender)
    assert len(sender.sent) == 1 and "uncertain" in sender.sent[0]
    assert rig.messages("signal:")[0].status is MessageStatus.UNCERTAIN


def test_unknown_send_error_is_uncertain(rig):
    rig.first_signal()
    sender = Sender(TimeoutError())
    flush(rig, sender)
    assert rig.messages("signal:")[0].status is MessageStatus.UNCERTAIN
    assert any("will not be sent again" in text for text in sender.sent)


def test_a_certain_failure_is_retried_in_order(rig):
    rig.first_signal()
    rig.feed(minute(1, 101.5, high=d("101.6"), open_=d(100)))
    sender = Sender(NotDelivered())
    assert flush(rig, sender) == 0
    assert flush(rig, sender) == 2
    assert sender.sent[0].startswith("SIGNAL") and "target 1" in sender.sent[1]


def test_a_signal_too_old_to_deliver_is_dropped_and_releases_its_risk(rig):
    rig.first_signal()
    rig.feed(minute(1, 101.5, high=d("101.6"), open_=d(100)))
    sender = Sender()
    flush(rig, sender, SIGNAL_TIME + timedelta(hours=1))
    assert [t.status for t in rig.read(lambda tx: tx.trades())] == [TradeStatus.RELEASED]
    assert rig.messages("signal:")[0].status is MessageStatus.EXPIRED
    assert rig.messages("follow-up:")[0].status is MessageStatus.CANCELLED
    assert len(sender.sent) == 1 and "could not be delivered" in sender.sent[0]


def test_follow_ups_are_queued_once(rig):
    rig.first_signal()
    candles = [minute(1, 100), minute(2, 101, high=d("101.2"))]
    rig.feed(*candles)
    rig.restart()
    rig.feed(*candles)
    assert [m.key.split(":")[2] for m in rig.messages("follow-up:")] == ["target-1"]
    assert rig.read(lambda tx: tx.signals())[0].status is SignalStatus.CLOSED


def test_no_second_signal_while_one_is_active(rig):
    rig.first_signal()
    rig.feed(event(4))
    assert len(rig.messages("signal:")) == 1
    assert [e.reason for e in rig.journal("blocked")] == ["signal-active"]


def test_a_skipped_signal_does_not_hold_back_the_next_one(rig):
    rig.first_signal()
    [trade] = rig.read(lambda tx: tx.trades())
    rig.control.report_skip("main", trade.signal.id, NOW)
    rig.feed(event(4))
    assert len(rig.messages("signal:")) == 2


def test_unreported_stop_locks_the_account_and_a_skip_report_reopens_it(tmp_path):
    rig = Rig(tmp_path / "bot.db", [account(daily_loss_limit_percent="1.5")])
    rig.first_signal()
    rig.feed(minute(1, 100), minute(2, 99, low=d("98.8")))
    [trade] = rig.read(lambda tx: tx.trades())
    view, _, locks = rig.control.status("main", NOW)
    assert not locks and view.day_pnl < -100
    rig.feed(event(4), event(5))  # a new signal does not fit what is left today
    assert [e.reason for e in rig.journal("blocked")] == ["would-breach-daily-loss"] * 2
    assert len(rig.messages("blocked:")) == 1  # announced once, journalled every time
    rig.control.report_skip("main", trade.signal.id, SIGNAL_TIME + timedelta(minutes=11))
    rig.feed(event(6))
    assert len(rig.messages("signal:")) == 2


def test_hard_limit_hit_blocks_with_a_clear_message(tmp_path):
    rig = Rig(tmp_path / "bot.db", [account(daily_loss_limit_percent=1)])
    rig.first_signal()
    assert not rig.read(lambda tx: tx.signals())  # its own risk would break the limit
    rig = Rig(tmp_path / "other.db", [account(daily_loss_limit_percent=2)])
    rig.first_signal()
    [trade] = rig.read(lambda tx: tx.trades())
    rig.control.report_fill("main", trade.signal.id, d(100), d(100), NOW)
    rig.control.report_exit("main", trade.signal.id, d("97.5"), NOW)
    [warning] = rig.messages("limit:")
    assert "DAILY LOSS LIMIT HIT" in warning.text
    rig.restart()
    rig.warm(4)
    rig.feed(minute(1, 97), event(4, 97))
    assert rig.journal("blocked")[-1].reason == "daily-loss-limit"


def test_each_account_gets_its_own_decision(tmp_path):
    accounts = [account(name="big"), account(name="tight", max_position_notional="50")]
    rig = Rig(tmp_path / "bot.db", accounts)
    rig.first_signal()
    [message] = rig.messages("signal:")
    assert "[big] size: 100" in message.text and "[tight] BLOCKED" in message.text
    assert [t.account for t in rig.read(lambda tx: tx.trades())] == ["big"]


def test_reports_are_checked(rig):
    rig.first_signal()
    [trade] = rig.read(lambda tx: tx.trades())
    key = trade.signal.id
    with pytest.raises(ReportError, match="fill before the exit"):
        rig.control.report_exit("main", key, d(101), NOW)
    rig.control.report_fill("main", key, d(10), d("100.2"), NOW)
    with pytest.raises(ReportError, match="at most"):
        rig.control.report_exit("main", key, d(101), NOW, qty=d(11))
    rig.control.report_exit("main", key, d(101), NOW, qty=d(4), fee=d(0))
    rig.control.report_exit("main", key, d(99), NOW, fee=d(0))
    [trade] = rig.read(lambda tx: tx.trades())
    assert trade.status is TradeStatus.CLOSED
    assert sum(e.pnl for e in trade.exits) == d("-4.0")  # 4 x 0.8 - 6 x 1.2
    with pytest.raises(ReportError):
        rig.control.report_skip("main", key, NOW)
    with pytest.raises(ReportError, match="unknown account"):
        rig.control.report_skip("nobody", key, NOW)


def test_pause_holds_signals_but_not_follow_ups(rig):
    rig.first_signal()
    rig.control.pause(NOW)
    rig.restart()
    assert rig.control.paused()  # survives a restart
    rig.warm(4)
    rig.feed(minute(1, 100), minute(2, 98, low=d("97.9")), event(4, 98))
    assert rig.messages("follow-up:")
    assert rig.journal("blocked")[-1].reason == "paused"
    assert rig.control.resume(NOW)
    rig.feed(event(5, 98))
    assert len(rig.messages("signal:")) == 2


def test_kill_switch(rig):
    rig.first_signal()
    rig.control.kill(NOW)
    rig.restart()
    assert rig.control.killed()
    rig.warm(4)
    assert rig.messages("signal:")[0].status is MessageStatus.CANCELLED
    assert [t.status for t in rig.read(lambda tx: tx.trades())] == [TradeStatus.RELEASED]
    rig.feed(minute(1, 100), minute(2, 98, low=d("97.9")), event(4, 98))
    assert not rig.messages("follow-up:")
    assert rig.journal("blocked")[-1].reason == "killed"
    sender = Sender()
    flush(rig, sender)
    assert len(sender.sent) == 1 and "KILL SWITCH ON" in sender.sent[0]
    assert rig.control.resume(NOW) is False  # resume cannot lift it
    rig.feed(event(5, 98))
    assert len(rig.messages("signal:")) == 1
    rig.control.unkill(NOW)
    rig.feed(event(6, 98))
    assert len(rig.messages("signal:")) == 2


def test_account_reset_lifts_a_drawdown_lock(tmp_path):
    rig = Rig(tmp_path / "bot.db", [account(max_drawdown={"limit_percent": 5})])
    rig.first_signal()
    [trade] = rig.read(lambda tx: tx.trades())
    rig.control.report_fill("main", trade.signal.id, d(100), d(100), NOW)
    rig.control.report_exit("main", trade.signal.id, d(94), NOW)
    assert rig.control.status("main", NOW)[2] == ["max-drawdown"]
    rig.control.reset_account("main", NOW + timedelta(minutes=1))
    view, _, locks = rig.control.status("main", NOW + timedelta(minutes=2))
    assert not locks and view.equity == d(10000)


def test_health_problems_are_journalled_and_queued_once(rig):
    problem = SourceError(SERIES, NOW, "offline")
    rig.feed(problem, problem)
    assert len(rig.messages("health:")) == 1 and len(rig.journal("health")) == 1


def test_delayed_follow_up_is_marked(rig):
    rig.first_signal()
    rig.feed(minute(1, 98, kind=CandleKind.BACKFILL, delay=3600, open_=d(100), low=d("97.9")))
    assert "[delayed" in rig.messages("follow-up:")[0].text


# -- the whole live loop, restarted ------------------------------------------------------


class Exchange:
    """Flat at 100, with one dip below the stop while the process is down."""

    max_page = 1000

    def __init__(self, minutes, dip=None):
        self.now = START + timedelta(minutes=minutes, seconds=10)
        self.dip = dip
        self.offline = False

    async def sleep(self, seconds):
        self.now += timedelta(seconds=seconds)

    async def server_time(self):
        if self.offline:
            raise TransientDataError("offline")
        return self.now

    async def fetch_candles(self, series, since, limit):
        step = series.timeframe.duration
        first = max(0, -((START - since) // step))
        found = []
        for index in range(first, (self.now - START) // step + 1)[:limit]:
            opens = START + step * index
            hit = self.dip is not None and opens <= START + timedelta(minutes=self.dip) < (
                opens + step
            )
            found.append(candle(index, 100, series=series, high="100.2", low=98 if hit else "99.8"))
        return found

    async def instrument(self, symbol):
        return INSTRUMENT

    async def close(self):
        pass


def live(store, exchange, sender, cycles, executor=None):
    config = AppConfig.model_validate(
        {
            "accounts": [{"name": "main", "initial_balance": "10000"}],
            "strategies": [{"name": "always_long", "symbol": SYMBOL, "timeframe": "5m"}],
        }
    )
    asyncio.run(
        run_live(
            config,
            store,
            exchange,
            Dispatcher(store, sender),
            clock=lambda: exchange.now,
            sleep=exchange.sleep,
            max_cycles=cycles,
            executor=executor,
        )
    )


@pytest.fixture
def registered(monkeypatch):
    class Registered(AlwaysLong):
        def __init__(self, params=None, warmup_multiplier=10):
            super().__init__()

    Registered.params_model = AlwaysLong.params_model
    monkeypatch.setitem(STRATEGIES, "always_long", Registered)


def test_restart_replays_what_was_missed(tmp_path, registered):
    store = Store.sqlite(tmp_path / "bot.db")
    sender = Sender()
    exchange = Exchange(minutes=20)
    live(store, exchange, sender, cycles=10)  # about five minutes of running
    first = [t for t in sender.sent if t.startswith("SIGNAL")]
    assert len(first) == 1  # the signal of the first candle that closed while running

    # Down for an hour; the market hit the stop meanwhile.
    exchange.now += timedelta(hours=1)
    exchange.dip = 33
    sender.sent.clear()
    live(store, exchange, sender, cycles=0)

    with store.transaction() as tx:
        suppressed = [e for e in tx.journal("suppressed") if e.reason == "late"]
        signals = tx.signals()
    assert len(suppressed) >= 10  # every missed candle's idea was journalled
    assert any("stop 99 reached" in t for t in sender.sent)
    assert any("[delayed" in t for t in sender.sent)
    assert sum(s.status is SignalStatus.CLOSED for s in signals) == 1
    assert first[0] not in sender.sent

    # A second restart straight away changes nothing and sends nothing again.
    sender.sent.clear()
    live(store, exchange, sender, cycles=0)
    with store.transaction() as tx:
        assert tx.signals() == signals
    assert not [t for t in sender.sent if "Entry (reference)" in t or "reached" in t]


def test_a_stop_in_the_last_minute_of_a_day_counts_for_that_day(tmp_path):
    rig = Rig(tmp_path / "bot.db", [account(daily_loss_limit_percent=50)])
    rig.first_signal()
    midnight = START + timedelta(days=1)
    rig.feed(minute(1, 100))
    rig.feed(minute(0, 98, start=midnight - timedelta(minutes=1), open_=d(100)))
    view, _, _ = rig.control.status("main", midnight + timedelta(minutes=1))
    assert view.day_pnl == 0 and view.balance < d(10000)


def test_the_live_loop_places_paper_orders(tmp_path, registered):
    store = Store.sqlite(tmp_path / "bot.db")
    executor = Executor(store, PaperBroker(), "main")
    live(store, Exchange(minutes=20), Sender(), cycles=10, executor=executor)
    with store.transaction() as tx:
        orders = tx.orders("paper")
    assert [o.role for o in orders].count(Role.ENTRY) >= 1
    assert any(o.role is Role.STOP for o in orders)


def test_history_is_resumable_before_the_first_live_candle_of_a_series(rig):
    rig.warm(4)
    rig.feed(minute(1, 100))
    assert set(rig.read(lambda tx: tx.cursors())) == {SERIES, MINUTE}


def test_a_settings_change_restarts_the_engine_and_carries_on(tmp_path, registered):
    store = Store.sqlite(tmp_path / "bot.db")
    sender = Sender()
    exchange = Exchange(minutes=20)
    built = []

    async def scenario():
        reload = asyncio.Event()
        original = exchange.instrument

        async def instrument(symbol):
            built.append(symbol)
            if len(built) == 1:
                reload.set()  # a /set arrives while the engine is starting
                await asyncio.sleep(0)
            return await original(symbol)

        exchange.instrument = instrument
        config = AppConfig.model_validate(
            {
                "accounts": [{"name": "main", "initial_balance": "10000"}],
                "strategies": [{"name": "always_long", "symbol": SYMBOL, "timeframe": "5m"}],
            }
        )
        await run_live(
            config,
            store,
            exchange,
            Dispatcher(store, sender),
            clock=lambda: exchange.now,
            sleep=exchange.sleep,
            max_cycles=10,
            reload=reload,
        )

    asyncio.run(scenario())
    assert len(built) == 2
    assert len([t for t in sender.sent if t.startswith("SIGNAL")]) == 1


def test_minute_candles_are_watched_for_signal_symbols(rig):
    assert rig.service.watched_series() == {SERIES: 4, MINUTE: 1}
