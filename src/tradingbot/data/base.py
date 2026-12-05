"""Data layer interfaces. A new platform is added by implementing one of them.

``DataAdapter`` is what the engine consumes. Push sources (CSV, simulation, a future
WebSocket) implement it directly. Request/response sources only implement
``CandleFetcher`` and are wrapped in ``PollingFeed``.
"""

from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.events import MarketEvent
from tradingbot.domain.instrument import Instrument


class DataSourceError(Exception):
    """The source returned an error that retrying will not fix."""


class TransientDataError(DataSourceError):
    """A temporary failure: retry with backoff."""


class RateLimitError(TransientDataError):
    """The source asked us to slow down."""


class DataAdapter(Protocol):
    def stream(self, series: Sequence[SeriesKey]) -> AsyncIterator[MarketEvent]: ...


class CandleFetcher(Protocol):
    max_page: int

    async def server_time(self) -> datetime: ...

    async def fetch_candles(self, series: SeriesKey, since: datetime, limit: int) -> list[Candle]:
        """Candles opening at or after ``since``, oldest first. May include a forming one."""
        ...

    async def instrument(self, symbol: str) -> Instrument: ...

    async def close(self) -> None: ...


class FundingFetcher(CandleFetcher, Protocol):
    """A fetcher of a perpetual market, needed only by strategies that use funding."""

    async def fetch_funding_rates(
        self, symbol: str, since: datetime
    ) -> list[tuple[datetime, Decimal]]:
        """Settled payments at or after ``since``, oldest first."""
        ...
