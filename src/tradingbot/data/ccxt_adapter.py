"""PUBLIC market data from crypto exchanges through CCXT.

No API keys are accepted here by design: market data does not need them.
"""

from collections.abc import Awaitable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, TypeVar

import ccxt
import ccxt.async_support as ccxt_async

from tradingbot.data.base import DataSourceError, RateLimitError, TransientDataError
from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import to_decimal
from tradingbot.domain.timeframe import EPOCH

T = TypeVar("T")

# name used in configuration -> (CCXT exchange id, options). USDT perpetuals only.
EXCHANGES: dict[str, tuple[str, dict[str, Any]]] = {
    "binance": ("binanceusdm", {}),
    "bybit": ("bybit", {"options": {"defaultType": "swap"}}),
}


class CcxtFetcher:
    """Implements ``CandleFetcher``."""

    max_page = 1000

    def __init__(self, exchange: str, client: Any = None) -> None:
        if exchange not in EXCHANGES:
            raise ValueError(f"unsupported exchange {exchange!r}; known: {sorted(EXCHANGES)}")
        if client is None:
            exchange_id, options = EXCHANGES[exchange]
            client = getattr(ccxt_async, exchange_id)({"enableRateLimit": True, **options})
        self._client = client

    async def server_time(self) -> datetime:
        milliseconds = await self._call(self._client.fetch_time())
        return EPOCH + timedelta(milliseconds=int(milliseconds))

    async def fetch_candles(self, series: SeriesKey, since: datetime, limit: int) -> list[Candle]:
        rows = await self._call(
            self._client.fetch_ohlcv(
                series.symbol,
                series.timeframe.value,
                since=(since - EPOCH) // timedelta(milliseconds=1),
                limit=min(limit, self.max_page),
            )
        )
        try:
            candles = [
                Candle(
                    series,
                    EPOCH + timedelta(milliseconds=int(row[0])),
                    *(to_decimal(value) for value in row[1:6]),
                )
                for row in rows
            ]
        except (ValueError, TypeError, ArithmeticError) as error:
            raise DataSourceError(f"{series}: malformed candle data: {error}") from error
        return sorted(candles, key=lambda c: c.open_time)

    async def fetch_funding_rates(self, symbol: str, since: datetime) -> list[tuple[datetime, Any]]:
        """Historical funding payments at or after ``since`` as (time, rate)."""
        rows = await self._call(
            self._client.fetch_funding_rate_history(
                symbol, since=(since - EPOCH) // timedelta(milliseconds=1), limit=self.max_page
            )
        )
        return sorted(
            (EPOCH + timedelta(milliseconds=int(r["timestamp"])), to_decimal(r["fundingRate"]))
            for r in rows
        )

    async def instrument(self, symbol: str) -> Instrument:
        await self._call(self._client.load_markets())
        try:
            market = self._client.market(symbol)
        except ccxt.BadSymbol as error:
            raise DataSourceError(f"unknown symbol: {symbol}") from error
        if not (market.get("swap") and market.get("linear")):
            raise DataSourceError(f"{symbol} is not a linear perpetual contract")
        if to_decimal(market.get("contractSize") or 1) != 1:
            raise DataSourceError(f"{symbol}: contract size other than 1 is not supported")
        if self._client.precisionMode != ccxt.TICK_SIZE:
            raise DataSourceError("exchange does not report precision as tick sizes")
        precision, limits = market["precision"], market["limits"]
        step = to_decimal(precision["amount"])
        minimum = limits["amount"].get("min")
        notional = (limits.get("cost") or {}).get("min")
        return Instrument(
            symbol,
            tick_size=to_decimal(precision["price"]),
            qty_step=step,
            min_qty=to_decimal(minimum) if minimum is not None else step,
            min_notional=to_decimal(notional) if notional is not None else Decimal(0),
        )

    async def close(self) -> None:
        await self._client.close()

    @staticmethod
    async def _call(request: Awaitable[T]) -> T:
        try:
            return await request
        except (ccxt.RateLimitExceeded, ccxt.DDoSProtection) as error:
            raise RateLimitError(str(error)) from error
        except ccxt.NetworkError as error:
            raise TransientDataError(str(error)) from error
        except ccxt.BaseError as error:
            raise DataSourceError(str(error)) from error
