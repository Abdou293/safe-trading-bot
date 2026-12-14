"""Live signal mode: public market data in, messages out.

Orders exist only if paper or testnet execution is switched on in the configuration.
"""

import asyncio
import contextlib
from collections.abc import Callable
from datetime import datetime, timedelta

from tradingbot.app.config import AppConfig, entry_key, with_overrides
from tradingbot.app.service import SignalService
from tradingbot.data.base import CandleFetcher, TransientDataError
from tradingbot.data.polling import PollingFeed, utc_now
from tradingbot.data.retry import BackoffPolicy, Sleep, call_with_backoff
from tradingbot.domain.events import CandleEvent, CandleKind
from tradingbot.domain.instrument import Instrument
from tradingbot.execution.executor import Executor
from tradingbot.execution.paper import PaperBroker
from tradingbot.persistence.store import Store
from tradingbot.signals.outbox import Dispatcher, MessageKind

SYNC_SECONDS = 5


async def _sync_execution(executor: Executor, clock: Callable[[], datetime]) -> None:
    """Fills and the kill switch are noticed without waiting for market data."""
    while True:
        await asyncio.sleep(SYNC_SECONDS)
        await asyncio.shield(executor.sync(clock()))


async def _instruments(
    config: AppConfig, fetcher: CandleFetcher, sleep: Sleep
) -> dict[str, Instrument]:
    """Exchange precision rules. An outage at start-up is waited out."""
    backoff = BackoffPolicy()
    found = {}
    for symbol in sorted({entry.symbol for entry in config.strategies}):
        while symbol not in found:
            try:
                found[symbol] = await call_with_backoff(
                    lambda symbol=symbol: fetcher.instrument(symbol), backoff, sleep
                )
            except TransientDataError:
                await sleep(backoff.max_seconds)
    return found


async def run_live(
    config: AppConfig,
    store: Store,
    fetcher: CandleFetcher,
    dispatcher: Dispatcher,
    *,
    clock: Callable[[], datetime] = utc_now,
    sleep: Sleep | None = None,
    max_cycles: int | None = None,
    reload: asyncio.Event | None = None,
    executor: Executor | None = None,
) -> None:
    """Runs until stopped. Safe to restart at any moment.

    Setting ``reload`` rebuilds the engine from the stored settings and carries on from
    where it was, which is the same path as a restart.
    """
    dispatcher.recover(clock())
    reload = reload or asyncio.Event()
    syncing = asyncio.create_task(_sync_execution(executor, clock)) if executor else None
    try:
        while True:
            reload.clear()
            session = asyncio.create_task(
                _session(config, store, fetcher, dispatcher, clock, sleep, max_cycles, executor)
            )
            changed = asyncio.create_task(reload.wait())
            running = {session, changed} | ({syncing} if syncing else set())
            try:
                await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                if syncing and syncing.done():
                    syncing.result()  # an unexpected failure stops the process
            finally:
                changed.cancel()
                if not session.done():
                    session.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await session
            if not reload.is_set():
                return
    finally:
        if syncing:
            syncing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await syncing


async def _session(
    config: AppConfig,
    store: Store,
    fetcher: CandleFetcher,
    dispatcher: Dispatcher,
    clock: Callable[[], datetime],
    sleep: Sleep | None,
    max_cycles: int | None,
    executor: Executor | None,
) -> None:
    with store.transaction() as tx:
        config, problems = with_overrides(config, tx.overrides())
        for problem in problems:
            tx.enqueue(f"override:{problem}"[:200], MessageKind.HEALTH, problem, clock())
    instruments = await _instruments(config, fetcher, sleep or asyncio.sleep)
    if executor and isinstance(executor.broker, PaperBroker):
        executor.broker.instruments = instruments
    engine = config.build_engine(instruments, include_disabled=True)
    service = SignalService(
        store,
        engine,
        instruments,
        config.accounts,
        exchange=config.exchange,
        latency=timedelta(seconds=config.tracking_latency_seconds),
        max_delay=timedelta(seconds=config.max_signal_delay_seconds),
        disabled=[entry_key(entry) for entry in config.strategies if not entry.enabled],
    )
    watched = service.watched_series()
    with store.transaction() as tx:
        resume = {key: moment for key, moment in tx.cursors().items() if key in watched}
    timing = {"sleep": sleep} if sleep else {}
    feed = PollingFeed(
        fetcher,
        watched,
        funding_symbols=engine.required_funding(),
        resume_from=resume,
        clock=clock,
        max_cycles=max_cycles,
        **timing,
    )
    # Shielded: a reload must never interrupt a delivery half way.
    await asyncio.shield(dispatcher.flush(clock()))
    async for event in feed.stream(list(watched)):
        service.handle(event)
        if executor:
            await asyncio.shield(executor.on_event(event))
        if not (isinstance(event, CandleEvent) and event.kind is CandleKind.HISTORY):
            await asyncio.shield(dispatcher.flush(clock()))
