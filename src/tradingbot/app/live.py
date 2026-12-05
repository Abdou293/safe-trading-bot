"""Live signal mode: public market data in, messages out. No orders are placed."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

from tradingbot.app.config import AppConfig
from tradingbot.app.service import SignalService
from tradingbot.data.base import CandleFetcher, TransientDataError
from tradingbot.data.polling import PollingFeed, utc_now
from tradingbot.data.retry import BackoffPolicy, Sleep, call_with_backoff
from tradingbot.domain.events import CandleEvent, CandleKind
from tradingbot.domain.instrument import Instrument
from tradingbot.persistence.store import Store
from tradingbot.signals.outbox import Dispatcher, Sender


async def _instruments(
    config: AppConfig, fetcher: CandleFetcher, sleep: Sleep
) -> dict[str, Instrument]:
    """Exchange precision rules. An outage at start-up is waited out."""
    backoff = BackoffPolicy()
    found = {}
    for symbol in sorted({entry.symbol for entry in config.strategies if entry.enabled}):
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
    sender: Sender,
    *,
    clock: Callable[[], datetime] = utc_now,
    sleep: Sleep | None = None,
    max_cycles: int | None = None,
) -> None:
    """Runs until stopped. Safe to restart at any moment."""
    timing = {"sleep": sleep} if sleep else {}
    dispatcher = Dispatcher(store, sender)
    dispatcher.recover(clock())
    instruments = await _instruments(config, fetcher, sleep or asyncio.sleep)
    engine = config.build_engine(instruments)
    service = SignalService(
        store,
        engine,
        instruments,
        config.accounts,
        exchange=config.exchange,
        latency=timedelta(seconds=config.tracking_latency_seconds),
        max_delay=timedelta(seconds=config.max_signal_delay_seconds),
    )
    watched = service.watched_series()
    with store.transaction() as tx:
        resume = {key: moment for key, moment in tx.cursors().items() if key in watched}
    feed = PollingFeed(
        fetcher,
        watched,
        funding_symbols=engine.required_funding(),
        resume_from=resume,
        clock=clock,
        max_cycles=max_cycles,
        **timing,
    )
    await dispatcher.flush(clock())
    async for event in feed.stream(list(watched)):
        service.handle(event)
        if not (isinstance(event, CandleEvent) and event.kind is CandleKind.HISTORY):
            await dispatcher.flush(clock())
