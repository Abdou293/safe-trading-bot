import asyncio
from datetime import timedelta
from decimal import Decimal

import ccxt
import pytest

from conftest import INSTRUMENT, SERIES, START, SYMBOL, candle, collect
from tradingbot.data.base import DataSourceError, RateLimitError, TransientDataError
from tradingbot.data.ccxt_adapter import CcxtFetcher
from tradingbot.data.csv_adapter import CsvAdapter
from tradingbot.data.retry import BackoffPolicy, call_with_backoff
from tradingbot.data.simulated import Faults, SimulatedAdapter, generate_candles

HEADER = "timestamp,open,high,low,close,volume\n"


def test_csv_reads_both_timestamp_formats(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text(
        HEADER + "2026-03-02T00:00:00+00:00,100,101,99,100.5,3\n1772409900000,100.5,102,100,101,4\n"
    )
    events = collect(CsvAdapter({SERIES: path}).stream([SERIES]))
    assert [e.candle.open_time for e in events] == [START, START + timedelta(minutes=5)]
    assert events[0].candle.close == Decimal("100.5")
    assert events[0].received_at == events[0].candle.close_time


@pytest.mark.parametrize(
    "content",
    [
        "time,open\n1,2\n",
        HEADER + "2026-03-02T00:00:00,1,1,1,1,1\n",  # no time zone
        HEADER + "1772409600000,abc,1,1,1,1\n",
        HEADER + "1772409600000,100,90,99,100,1\n",
    ],
)
def test_csv_rejects_bad_files(tmp_path, content):
    path = tmp_path / "data.csv"
    path.write_text(content)
    with pytest.raises(DataSourceError):
        collect(CsvAdapter({SERIES: path}).stream([SERIES]))


def test_simulated_data_is_reproducible():
    first = generate_candles(SERIES, INSTRUMENT, START, 50, seed=1)
    assert first == generate_candles(SERIES, INSTRUMENT, START, 50, seed=1)
    assert first != generate_candles(SERIES, INSTRUMENT, START, 50, seed=2)


def test_simulated_faults():
    faults = Faults(drop=frozenset({1}), duplicate=frozenset({2}), delay={3: timedelta(hours=1)})
    data = {SERIES: [candle(i) for i in range(4)]}
    events = collect(SimulatedAdapter(data, faults).stream([SERIES]))
    assert [e.candle for e in events] == [candle(0), candle(2), candle(2), candle(3)]
    assert events[-1].received_at == candle(3).close_time + timedelta(hours=1)


def test_backoff_grows_and_waits_longer_when_rate_limited():
    policy = BackoffPolicy(attempts=4, base_seconds=1, max_seconds=3, rate_limit_seconds=30)
    waits, errors = [], [TransientDataError(), TransientDataError(), RateLimitError()]

    async def sleep(seconds):
        waits.append(seconds)

    async def flaky():
        if errors:
            raise errors.pop(0)
        return "ok"

    assert asyncio.run(call_with_backoff(flaky, policy, sleep)) == "ok"
    assert waits == [1, 2, 30]


def test_backoff_gives_up_and_never_retries_permanent_errors():
    calls = []

    async def sleep(seconds):
        pass

    def failing(error):
        async def operation():
            calls.append(1)
            raise error

        return operation

    with pytest.raises(TransientDataError):
        asyncio.run(call_with_backoff(failing(TransientDataError()), BackoffPolicy(3), sleep))
    assert len(calls) == 3
    calls.clear()
    with pytest.raises(DataSourceError):
        asyncio.run(call_with_backoff(failing(DataSourceError()), BackoffPolicy(3), sleep))
    assert len(calls) == 1


class FakeClient:
    precisionMode = ccxt.TICK_SIZE

    def __init__(self, rows=(), error=None):
        self.rows, self.error = list(rows), error

    async def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):
        if self.error:
            raise self.error
        return self.rows

    async def load_markets(self):
        return {}

    def market(self, symbol):
        return {
            "swap": True,
            "linear": True,
            "contractSize": 1.0,
            "precision": {"price": 0.1, "amount": 0.001},
            "limits": {"amount": {"min": 0.001}, "cost": {"min": 100.0}},
        }


def test_ccxt_rows_become_exact_decimals():
    rows = [[1772409600000, 63000.1, 63100.0, 62900.5, 63050.7, 12.345]]
    fetcher = CcxtFetcher("binance", FakeClient(rows))
    [result] = asyncio.run(fetcher.fetch_candles(SERIES, START, 10))
    assert (result.open_time, result.close) == (START, Decimal("63050.7"))
    assert asyncio.run(fetcher.instrument(SYMBOL)) == INSTRUMENT


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (ccxt.RateLimitExceeded("slow down"), RateLimitError),
        (ccxt.RequestTimeout("timeout"), TransientDataError),
        (ccxt.BadSymbol("nope"), DataSourceError),
    ],
)
def test_ccxt_errors_are_classified(raised, expected):
    fetcher = CcxtFetcher("bybit", FakeClient(error=raised))
    with pytest.raises(expected) as caught:
        asyncio.run(fetcher.fetch_candles(SERIES, START, 10))
    assert type(caught.value) is expected


@pytest.mark.parametrize("exchange", ["binance", "bybit"])
def test_real_client_is_rate_limited_and_has_no_credentials(exchange):
    async def inspect():
        fetcher = CcxtFetcher(exchange)
        client = fetcher._client
        try:
            return client.enableRateLimit, client.apiKey, client.secret
        finally:
            await fetcher.close()

    limited, key, secret = asyncio.run(inspect())
    assert limited and not key and not secret
