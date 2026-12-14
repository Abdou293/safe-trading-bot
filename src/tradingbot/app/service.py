"""Turns market events into stored signals, follow-ups and queued messages.

Everything one event causes is committed in a single transaction, together with the
position in the data stream. Time comes from the events.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timedelta

from tradingbot.app.accounts import KILLED, PAUSED, judge, start_day
from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.events import CandleEvent, CandleKind, MarketEvent
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.engine.engine import Engine
from tradingbot.engine.outputs import EngineOutput, HealthAlert, SignalCandidate, SuppressedIdea
from tradingbot.persistence.store import JournalEntry, Store, StrategyKey, Transaction
from tradingbot.risk.config import AccountConfig
from tradingbot.risk.ledger import Trade, last_moment
from tradingbot.risk.tracker import DAILY, DRAWDOWN, assess
from tradingbot.signals.format import follow_up_message, signal_message
from tradingbot.signals.models import Signal, SignalStatus, signal_id
from tradingbot.signals.outbox import DROPPED, MessageKind, signal_key
from tradingbot.signals.tracker import FollowUpKind, advance

TRACKING = Timeframe.M1

# Blocks caused by a limit get their own message, once per account and day.
ANNOUNCED = (
    DAILY,
    DRAWDOWN,
    "would-breach-daily-loss",
    "would-breach-max-drawdown",
    "max-trades-per-day",
)


class SignalService:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        instruments: Mapping[str, Instrument],
        accounts: Sequence[AccountConfig],
        *,
        exchange: str,
        latency: timedelta = timedelta(seconds=60),
        max_delay: timedelta = timedelta(seconds=60),
        disabled: Collection[StrategyKey] = (),  # switched off in the configuration file
    ) -> None:
        if not accounts:
            raise ValueError("at least one account must be configured")
        self._store = store
        self._engine = engine
        self._instruments = dict(instruments)
        self._accounts = list(accounts)
        self._exchange = exchange
        self._latency = latency
        self._max_delay = max_delay
        self._disabled = set(disabled)
        self._warmed: dict[SeriesKey, datetime] = {}  # history not yet noted as processed

    def watched_series(self) -> dict[SeriesKey, int]:
        """Series the data source must deliver, with the history each one needs."""
        watched = self._engine.required_history()
        with self._store.transaction() as tx:
            symbols = {key.symbol for key in watched}
            symbols |= {signal.series.symbol for signal in tx.active_signals()}
            symbols |= tx.order_symbols()
        for symbol in sorted(symbols):
            watched.setdefault(SeriesKey(symbol, TRACKING), 1)
        return watched

    def handle(self, event: MarketEvent) -> None:
        if not isinstance(event, CandleEvent):
            outputs = self._engine.process(event)
            if outputs:
                with self._store.transaction() as tx:
                    self._apply(tx, outputs)
            return

        series = event.series
        bound = series in self._engine.required_history()
        outputs = self._engine.process(event) if bound else []
        if event.kind is CandleKind.HISTORY and not outputs:
            # Warm-up only. Its position is saved with the next transaction, so that a
            # series with long candles is resumable before its first live one closes.
            self._warmed[series] = event.candle.close_time
            return
        with self._store.transaction() as tx:
            for key, close_time in self._warmed.items():
                tx.advance_cursor(key, close_time)
            self._warmed.clear()
            if series.timeframe is TRACKING and event.kind is not CandleKind.HISTORY:
                self._track(tx, event)
            self._apply(tx, outputs)
            tx.advance_cursor(series, event.candle.close_time)

    # -- following signals and prices ----------------------------------------------------

    def _track(self, tx: Transaction, event: CandleEvent) -> None:
        candle = event.candle
        # What happens inside a candle belongs to the day it traded in, also for the one
        # that closes exactly at the daily reset.
        now = last_moment(candle.close_time)
        for account in self._accounts:
            start_day(tx, account, now)
        delayed = (
            event.kind is not CandleKind.LIVE
            or event.received_at - candle.close_time > self._max_delay
        )
        for signal in tx.active_signals(candle.series.symbol):
            updated, follow_ups = advance(signal, candle, self._latency)
            if updated == signal:
                continue
            tx.save_signal(updated)
            if updated.status is SignalStatus.EXPIRED:
                tx.release_reservations(updated.id)
            parent = tx.message(signal_key(updated.id))
            silent = tx.flag(KILLED) or (parent is not None and parent.status in DROPPED)
            for follow_up in follow_ups:
                name = follow_up.kind.value
                if follow_up.kind is FollowUpKind.TARGET:
                    name = f"{name}-{follow_up.number}"
                text = follow_up_message(updated, follow_up, delayed)
                tx.record(_entry(updated, f"follow-up:{updated.id}:{name}", now, "follow-up", name))
                if not silent:
                    tx.enqueue(
                        f"follow-up:{updated.id}:{name}",
                        MessageKind.FOLLOW_UP,
                        text,
                        now,
                        signal_id=updated.id,
                    )
        tx.set_mark(candle.series.symbol, candle.close, candle.close_time)
        for account in self._accounts:
            judge(tx, account, now)

    # -- engine outputs ------------------------------------------------------------------

    def _apply(self, tx: Transaction, outputs: Sequence[EngineOutput]) -> None:
        for output in outputs:
            match output:
                case SignalCandidate():
                    self._signal(tx, output)
                case SuppressedIdea():
                    signal = self._build(output)
                    reason = output.reason.value
                    tx.record(
                        _entry(
                            signal,
                            f"suppressed:{signal.id}",
                            signal.candle_close_time,
                            "suppressed",
                            reason,
                        )
                    )
                case HealthAlert():
                    self._health(tx, output)

    def _health(self, tx: Transaction, alert: HealthAlert) -> None:
        key = f"health:{alert.kind.value}:{alert.series}:{alert.at.isoformat()}"
        reason = f"{alert.kind.value}: {alert.message}"
        entry = JournalEntry(
            key,
            alert.at,
            "health",
            reason,
            alert.series.symbol,
            timeframe=alert.series.timeframe.value,
        )
        if tx.record(entry):
            tx.enqueue(key, MessageKind.HEALTH, f"HEALTH {alert.series}: {reason}", alert.at)

    def _build(self, output: SignalCandidate | SuppressedIdea) -> Signal:
        idea, series, closed = output.idea, output.series, output.candle_close_time
        return Signal(
            id=signal_id(self._exchange, output.strategy, series, closed, idea.direction),
            exchange=self._exchange,
            strategy=output.strategy,
            series=series,
            candle_close_time=closed,
            direction=idea.direction,
            entry=idea.entry,
            stop=idea.stop,
            targets=idea.targets,
            valid_until=closed + series.timeframe.duration * idea.valid_for_bars,
            tick_size=self._instruments[series.symbol].tick_size,
            reason=idea.reason,
            checked_until=closed,
        )

    def _enabled(self, tx: Transaction, signal: Signal) -> bool:
        key = (signal.strategy, signal.series.symbol, signal.series.timeframe.value)
        return tx.overrides().get(key, {}).get("enabled", key not in self._disabled)

    @staticmethod
    def _occupied(tx: Transaction, signal: Signal) -> bool:
        """Is an earlier signal of this strategy and series still in the market for someone?"""
        return any(
            other.strategy == signal.strategy
            and other.series == signal.series
            and any(trade.open_qty > 0 for trade in tx.trades(signal_id=other.id))
            for other in tx.active_signals(signal.series.symbol)
        )

    def _signal(self, tx: Transaction, candidate: SignalCandidate) -> None:
        signal = self._build(candidate)
        now = signal.candle_close_time
        if tx.signal(signal.id) is not None:
            return  # already handled

        held = None
        if tx.flag(KILLED):
            held = KILLED
        elif tx.flag(PAUSED):
            held = PAUSED
        elif not self._enabled(tx, signal):
            held = "disabled"
        elif self._occupied(tx, signal):
            held = "signal-active"  # as in the backtest: one position per strategy and series
        if held:
            tx.record(_entry(signal, f"blocked:{signal.id}", now, "blocked", held))
            return

        instrument = self._instruments[signal.series.symbol]
        decisions, days = [], {}
        for account in self._accounts:
            state, view = judge(tx, account, now)
            decision = assess(account, state, view, signal, instrument, now)
            decisions.append(decision)
            days[account.name] = view.day

        allowed = [d for d in decisions if d.allowed]
        if allowed:
            tx.save_signal(signal)
        for decision in decisions:
            if decision.allowed:
                continue
            reason = ", ".join(decision.blocks)
            tx.record(
                _entry(
                    signal,
                    f"blocked:{signal.id}:{decision.account}",
                    now,
                    "blocked",
                    reason,
                    decision.account,
                )
            )
            for rule in set(decision.blocks) & set(ANNOUNCED):
                tx.enqueue(
                    f"blocked:{decision.account}:{rule}:{days[decision.account]}",
                    MessageKind.RISK,
                    f"[{decision.account}] Signal {signal.id} blocked: {rule}. Further blocks "
                    "for this reason today are only journalled.",
                    now,
                )
        if not allowed:
            return

        for decision in allowed:
            tx.save_trade(Trade(decision.account, signal, decision.qty, now))
            tx.record(
                _entry(
                    signal,
                    f"signal:{signal.id}:{decision.account}",
                    now,
                    "signal",
                    signal.reason,
                    decision.account,
                )
            )
        tx.enqueue(
            signal_key(signal.id),
            MessageKind.SIGNAL,
            signal_message(signal, decisions),
            now,
            signal_id=signal.id,
            expires_at=signal.valid_until,
        )
        for account in self._accounts:
            judge(tx, account, now)


def _entry(
    signal: Signal,
    key: str,
    at: datetime,
    action: str,
    reason: str,
    account: str | None = None,
) -> JournalEntry:
    return JournalEntry(
        key,
        at,
        action,
        reason,
        signal.series.symbol,
        signal_id=signal.id,
        account=account,
        strategy=signal.strategy,
        timeframe=signal.series.timeframe.value,
        direction=signal.direction.value,
        entry=signal.entry,
        stop=signal.stop,
    )
