# Adding a data adapter

A new platform is one new module in `src/tradingbot/data/`. Strategies and the engine do
not change. None of the platforms discussed below is implemented yet.

## Choose the interface

| Your source | Implement | You get for free |
|---|---|---|
| You ask for candles (REST API, local database, terminal library) | `CandleFetcher` | Polling, closed-candle checks, backoff, gap backfill, stale-feed alerts through `PollingFeed` |
| It pushes data to you (WebSocket, message queue) | `DataAdapter` | Nothing: you emit the events yourself |

## `CandleFetcher` contract

```python
class CandleFetcher(Protocol):
    max_page: int

    async def server_time(self) -> datetime: ...
    async def fetch_candles(self, series, since, limit) -> list[Candle]: ...
    async def instrument(self, symbol) -> Instrument: ...
    async def close(self) -> None: ...
```

Rules:

1. All datetimes are UTC and timezone-aware. `open_time` is the candle **open**.
2. Prices and volumes are `Decimal`, converted with `domain.money.to_decimal`.
3. `server_time` is the source's clock. It decides whether a candle is closed.
4. `fetch_candles` returns candles opening at or after `since`, oldest first.
5. Raise `TransientDataError` for failures worth retrying, `RateLimitError` when asked to
   slow down and `DataSourceError` for everything else.
6. `instrument` returns the real tick size, quantity step and minimums.

Strategies that use funding rates (`Engine.required_funding()`) also need
`fetch_funding_rates(symbol, since)` (the `FundingFetcher` protocol), and the symbols passed
to `PollingFeed(funding_symbols=...)`. Push sources emit `FundingEvent` themselves, once a
payment has settled and before the candles that follow it.

## `DataAdapter` contract (push sources)

`stream(series)` yields events from `domain/events.py`:

- Preload `Engine.required_history()` candles as `CandleKind.HISTORY`.
- Emit a `CandleEvent` only once the candle is final, with `received_at` set.
- After a disconnect, emit `GapDetected`, send recovered candles as `BACKFILL`, then
  `GapResolved`.
- Emit `FeedStale`, `FeedRecovered` and `SourceError` as they happen.

A future WebSocket source can reuse a `CandleFetcher` for the preload and the backfill.

## Example: futures broker

- Implement `CandleFetcher` over the broker's market data API.
- Use read-only market data credentials from `.env`; never request trading permissions.
- Decide how to map continuous contracts and rolls, and document it.
- `Instrument` currently assumes one unit of price movement is worth one unit of account
  currency per unit of size. Futures need a contract multiplier added to `Instrument` and
  to position sizing and P&L.
- Exchange session breaks and weekends currently look like data gaps and trigger a new
  warm-up. A session calendar is required before using session-based markets.

## Example: MetaTrader 5 bridge

- The official `MetaTrader5` Python package runs on Windows next to the terminal. Run a
  small read-only bridge there that serves candles on localhost, and implement
  `CandleFetcher` as its client on the Linux side.
- Convert broker server time to UTC in the bridge, including its daylight saving rules.
- Lot sizes, contract sizes and session breaks need the same work as for futures.

## Checklist for any new adapter

- [ ] Tests with a fake source, no network
- [ ] Forming candle is never released
- [ ] Duplicates, gaps and outages behave like `tests/unit/test_polling.py`
- [ ] Symbol precision comes from the source
- [ ] No credentials in code or logs
