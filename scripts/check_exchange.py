"""Manual smoke test against PUBLIC exchange data (needs network, no keys).

    uv run python scripts/check_exchange.py binance

Prints the instrument rules, a short history and the next live 1-minute candle.
"""

import asyncio
import sys

from tradingbot.data.ccxt_adapter import CcxtFetcher
from tradingbot.data.polling import PollingFeed
from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.events import CandleEvent
from tradingbot.domain.timeframe import Timeframe

SERIES = SeriesKey("BTC/USDT:USDT", Timeframe.M1)


async def check(exchange: str) -> None:
    fetcher = CcxtFetcher(exchange)
    try:
        print(f"== {exchange}")
        print(await fetcher.instrument(SERIES.symbol))
        feed = PollingFeed(fetcher, {SERIES: 5}, max_cycles=1)
        async for event in feed.stream([SERIES]):
            if isinstance(event, CandleEvent):
                delay = (event.received_at - event.candle.close_time).total_seconds()
                print(
                    f"{event.kind.value:8} open={event.candle.open_time:%H:%M} "
                    f"close={event.candle.close:f} received {delay:.1f}s after candle close"
                )
            else:
                print(event)
    finally:
        await fetcher.close()


if __name__ == "__main__":
    asyncio.run(check(sys.argv[1] if len(sys.argv) > 1 else "binance"))
