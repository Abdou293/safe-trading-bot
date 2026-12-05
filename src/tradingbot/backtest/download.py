"""Download PUBLIC historical candles and funding rates for a backtest plan.

The files are local only (git-ignored); they are not redistributed with the project.
"""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from tradingbot.backtest.dataset import (
    candle_path,
    funding_path,
    write_candles,
    write_funding,
    write_manifest,
)
from tradingbot.backtest.plan import BacktestPlan
from tradingbot.data.base import CandleFetcher, DataSourceError
from tradingbot.data.ccxt_adapter import CcxtFetcher
from tradingbot.data.retry import BackoffPolicy, call_with_backoff
from tradingbot.domain.candle import Candle, SeriesKey

BACKOFF = BackoffPolicy(attempts=8)


async def fetch_range(
    fetcher: CandleFetcher, series: SeriesKey, start: datetime, end: datetime
) -> list[Candle]:
    """Every candle opening in ``[start, end)``. Holes in the source are kept as holes."""
    found: dict[datetime, Candle] = {}
    cursor = start
    while cursor < end:
        since = cursor
        batch = await call_with_backoff(
            lambda since=since: fetcher.fetch_candles(series, since, fetcher.max_page), BACKOFF
        )
        new = [c for c in batch if cursor <= c.open_time < end]
        if not new:
            break
        found.update((c.open_time, c) for c in new)
        cursor = new[-1].close_time
    return [found[key] for key in sorted(found)]


async def fetch_funding(
    fetcher: CcxtFetcher, symbol: str, start: datetime, end: datetime
) -> list[tuple[datetime, Decimal]]:
    found: dict[datetime, Decimal] = {}
    cursor = start
    while cursor < end:
        since = cursor
        batch = await call_with_backoff(
            lambda since=since: fetcher.fetch_funding_rates(symbol, since), BACKOFF
        )
        new = [(t, r) for t, r in batch if cursor <= t < end]
        if not new:
            break
        found.update(new)
        cursor = max(t for t, _ in new) + timedelta(milliseconds=1)
    return sorted(found.items())


async def _download(plan: BacktestPlan, directory: Path, report: Callable[[str], None]) -> None:
    end = plan.moment(plan.end)
    start = plan.moment(plan.warmup_start)
    fetcher = CcxtFetcher(plan.exchange)
    instruments, funding = {}, {}
    try:
        if await fetcher.server_time() < end:
            raise DataSourceError("the requested period has not finished yet")
        for symbol in plan.symbols:
            instruments[symbol] = await fetcher.instrument(symbol)
            for timeframe in plan.timeframes():
                series = SeriesKey(symbol, timeframe)
                candles = await fetch_range(fetcher, series, start, end)
                expected = (end - start) // timeframe.duration
                write_candles(candle_path(directory, series), candles)
                report(f"{series}: {len(candles)} candles ({expected - len(candles)} missing)")
            try:
                rates = await fetch_funding(fetcher, symbol, start, end)
            except DataSourceError as error:
                report(f"{symbol}: funding history unavailable ({error})")
                rates = []
            # Funding is normally paid at least three times a day; require full coverage.
            complete = bool(rates) and (
                rates[0][0] - start < timedelta(days=1) and end - rates[-1][0] < timedelta(days=1)
            )
            funding[symbol] = "historical" if complete else "fixed"
            if complete:
                write_funding(funding_path(directory, symbol), rates)
            report(f"{symbol}: {len(rates)} funding rates, using {funding[symbol]} funding")
    finally:
        await fetcher.close()
    write_manifest(
        directory,
        synthetic=False,
        source=f"{plan.exchange} USDT perpetuals, public REST API through CCXT",
        instruments=instruments,
        funding=funding,
    )


def download(plan: BacktestPlan, directory: Path, report: Callable[[str], None] = print) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    asyncio.run(_download(plan, directory, report))
