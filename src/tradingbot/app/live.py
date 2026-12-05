"""Live signal mode: public market data in, messages out. No orders are placed."""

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
from tradingbot.persistence.store import Store
from tradingbot.signals.outbox import Dispatcher, MessageKind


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
) -> None:
    """Runs until stopped. Safe to restart at any moment.

    Setting ``reload`` rebuilds the engine from the stored settings and carries on from
    where it was, which is the same path as a restart.
    """
    dispatcher.recover(clock())
    reload = reload or asyncio.Event()
    while True:
        reload.clear()
        session = asyncio.create_task(
            _session(config, store, fetcher, dispatcher, clock, sleep, max_cycles)
        )
        changed = asyncio.create_task(reload.wait())
        try:
            await asyncio.wait({session, changed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            changed.cancel()
            if not session.done():
                session.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await session
        if not reload.is_set():
            return


async def _session(
    config: AppConfig,
    store: Store,
    fetcher: CandleFetcher,
    dispatcher: Dispatcher,
    clock: Callable[[], datetime],
    sleep: Sleep | None,
    max_cycles: int | None,
) -> None:
    with store.transaction() as tx:
        config, problems = with_overrides(config, tx.overrides())
        for problem in problems:
            tx.enqueue(f"override:{problem}"[:200], MessageKind.HEALTH, problem, clock())
    instruments = await _instruments(config, fetcher, sleep or asyncio.sleep)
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
        if not (isinstance(event, CandleEvent) and event.kind is CandleKind.HISTORY):
            await asyncio.shield(dispatcher.flush(clock()))
