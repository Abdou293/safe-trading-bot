"""Builds the demo database: SYNTHETIC prices run through the real signal service.

Prices are a seeded random walk and the "user" who reports trades is simulated, so nothing
here is a market result or says anything about profitability. The same seed always gives
the same database. The seed is not chosen for its outcome.
"""

import asyncio
import os
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from tradingbot.app.config import AppConfig, entry_key
from tradingbot.app.control import Controller
from tradingbot.app.service import SignalService
from tradingbot.backtest.dataset import aggregate
from tradingbot.data.ordering import chronological
from tradingbot.data.simulated import generate_candles
from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.events import CandleEvent, CandleKind
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import round_to_step
from tradingbot.domain.timeframe import Timeframe
from tradingbot.persistence.store import Store
from tradingbot.signals.models import Signal, SignalStatus
from tradingbot.signals.outbox import Dispatcher, Message

SEED = 7
LIVE_FROM = datetime(2026, 3, 2, tzinfo=UTC)  # a Monday
WARM_UP = timedelta(days=7)
DURATION = timedelta(days=2, hours=15)  # Monday to Wednesday afternoon
FRESH = timedelta(hours=1)  # every price of the last hour is processed
# One 5-minute candle is left out on purpose, to show what a data gap looks like.
GAP_AT = LIVE_FROM + timedelta(days=1, hours=1)
GAP_SERIES = SeriesKey("BTC/USDT:USDT", Timeframe.M5)
START_PRICES = {"BTC/USDT:USDT": Decimal(60000), "ETH/USDT:USDT": Decimal(3000)}
TAKE, SKIP = 0.6, 0.25  # the rest is never reported


class _Silent:
    async def send(self, message: Message) -> None:
        pass


def build(database: Path, config: AppConfig, *, duration: timedelta = DURATION) -> None:
    """Write the demo database. It appears only once it is complete."""
    if not config.accounts:
        raise ValueError("the demo needs at least one account")
    database.parent.mkdir(parents=True, exist_ok=True)
    partial = database.with_name(database.name + ".partial")
    _remove(partial)
    store = Store.sqlite(partial, durable=False)
    try:
        asyncio.run(_run(store, config, duration))
    finally:
        store.close()
    _remove(database)
    os.replace(partial, database)


def _remove(database: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        database.with_name(database.name + suffix).unlink(missing_ok=True)


def _events(
    config: AppConfig, instruments: dict[str, Instrument], watched: list[SeriesKey], end: datetime
) -> list[CandleEvent]:
    start = LIVE_FROM - WARM_UP
    minutes = (end - start) // Timeframe.M1.duration
    candles = []
    for symbol in sorted({key.symbol for key in watched}):
        finest = generate_candles(
            SeriesKey(symbol, Timeframe.M1),
            instruments[symbol],
            start,
            minutes,
            seed=SEED,
            start_price=START_PRICES.get(symbol, Decimal(100)),
            volatility=0.0008,
        )
        for key in watched:
            if key.symbol != symbol:
                continue
            if key.timeframe is Timeframe.M1:
                candles += [c for c in finest if c.open_time >= LIVE_FROM]
            else:
                candles += aggregate(finest, key.timeframe)
    return [
        CandleEvent(
            candle,
            candle.close_time,
            CandleKind.HISTORY if candle.close_time <= LIVE_FROM else CandleKind.LIVE,
        )
        for candle in chronological(candles)
        if not (candle.series == GAP_SERIES and candle.open_time == GAP_AT)
    ]


async def _run(store: Store, config: AppConfig, duration: timedelta) -> None:
    instruments = config.offline_instruments()
    engine = config.build_engine(instruments, include_disabled=True)
    service = SignalService(
        store,
        engine,
        instruments,
        config.accounts,
        exchange=config.exchange,
        latency=timedelta(seconds=config.tracking_latency_seconds),
        max_delay=timedelta(seconds=config.max_signal_delay_seconds),
        disabled=[entry_key(e) for e in config.strategies if not e.enabled],
    )
    controller = Controller(store, config.accounts)
    dispatcher = Dispatcher(store, _Silent())
    reporter = _Reporter(store, controller, instruments)
    watched = list(service.watched_series())
    end = LIVE_FROM + duration
    followed: set[str] = set()  # symbols with a signal still in the market
    for event in _events(config, instruments, watched, end):
        # One-minute prices only matter while a signal is being followed. Skipping the
        # others changes no result and makes the build several times faster.
        series = event.series
        if (
            series.timeframe is Timeframe.M1
            and series.symbol not in followed
            and event.candle.close_time < end - FRESH
        ):
            continue
        service.handle(event)
        if event.kind is CandleKind.HISTORY:
            continue
        moment = event.candle.close_time
        await dispatcher.flush(moment)
        followed = reporter.step(moment)


class _Reporter:
    """A simulated person: takes some signals, skips some, forgets the rest."""

    def __init__(
        self, store: Store, controller: Controller, instruments: dict[str, Instrument]
    ) -> None:
        self._store = store
        self._controller = controller
        self._instruments = instruments
        self._seen: set[str] = set()
        self._waiting: dict[str, list[str]] = {}  # signal -> accounts that will take it
        self._open: dict[str, list[str]] = {}

    def step(self, now: datetime) -> set[str]:
        """Report what a person would by now. Returns the symbols still being followed."""
        with self._store.transaction() as tx:
            active = tx.active_signals()
            new = [s for s in active if s.id not in self._seen]
            followed = [tx.signal(i) for i in [*self._waiting, *self._open]]
        for signal in new:
            self._decide(signal, now)
        for signal in followed:
            assert signal is not None
            self._follow(signal, now)
        return {s.series.symbol for s in active}

    def _decide(self, signal: Signal, now: datetime) -> None:
        self._seen.add(signal.id)
        with self._store.transaction() as tx:
            accounts = [t.account for t in tx.trades(signal_id=signal.id)]
        for account in accounts:
            draw = random.Random(f"{SEED}:{signal.id}:{account}").random()
            if draw < TAKE:
                self._waiting.setdefault(signal.id, []).append(account)
            elif draw < TAKE + SKIP:
                self._controller.report_skip(account, signal.id, now)

    def _follow(self, signal: Signal, now: datetime) -> None:
        if signal.id in self._waiting and signal.status is not SignalStatus.PENDING:
            accounts = self._waiting.pop(signal.id)
            if signal.status is not SignalStatus.EXPIRED:
                for account in accounts:
                    self._fill(account, signal, now)
                self._open[signal.id] = accounts
        if signal.id in self._open and signal.status is SignalStatus.CLOSED:
            price = signal.stop if signal.outcome == "stop" else signal.targets[-1]
            for account in self._open.pop(signal.id):
                self._controller.report_exit(account, signal.id, price, now)

    def _fill(self, account: str, signal: Signal, now: datetime) -> None:
        with self._store.transaction() as tx:
            trade = tx.trade(account, signal.id)
        assert trade is not None
        slip = signal.entry * Decimal("0.0002") * signal.direction.sign
        price = round_to_step(
            signal.entry + slip, self._instruments[signal.series.symbol].tick_size
        )
        self._controller.report_fill(account, signal.id, trade.planned_qty, price, now)
        self._controller.add_note(signal.id, "Simulated demo report.", now)
