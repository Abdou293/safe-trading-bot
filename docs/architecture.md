# Architecture

Built: data adapters, session recording, engine, strategies, position sizing, backtester,
signals, account risk rules, persistence, Telegram delivery and control, the trade
journal, dashboard, health API, demo mode and optional paper and testnet execution.

```text
DataAdapter (PollingFeed + CcxtFetcher / CSV / Simulated)
        |  events: closed candles and health events, each with its own timestamps
        v
     Engine  -->  Strategy  -->  Risk sizing  -->  Prop-firm rules
        |
        v
   Signal sink:  Backtest fills | Paper | Telegram
        |
        v
   Database (signals, journal, state)  -->  Dashboard / API
```

## Backtest / live parity principles

- One engine. Only the data source and the output sink change between modes.
- Strategies receive closed candles only.
- Time comes from the data, never from the system clock.
- A signal ID is derived from the signal's inputs, so equal inputs give equal IDs.

## Event flow

| Input event | Engine behaviour |
|---|---|
| History candle | Fills the window; never evaluated |
| Live candle | Evaluated; becomes a signal candidate or a suppressed idea |
| Backfilled or delayed candle | Evaluated; any idea is suppressed as `late` |
| Identical duplicate | Ignored and counted |
| Changed or out-of-order candle | Ignored with a health alert |
| Break in candle continuity | Window cleared, health alert, warm-up again (`gap`) |
| Gap, stale feed, source error | Passed on as health alerts |

## From an event to a message

```text
market event --> SignalService --(one database transaction)--> signals, trades, journal,
                                                                outbox, stream position
outbox --> Dispatcher --> Sender (console or Telegram)
Telegram chat --> Commands --> Controller / StrategySettings --> database
```

See [signals and risk](signals-and-risk.md).

## Package layout

| Package | Responsibility |
|---|---|
| `domain` | Core models, Decimal money types, clock |
| `data` | Adapter interface, CCXT / CSV / simulated adapters, data quality checks |
| `engine` | The single event-driven engine |
| `strategies` | Strategy interface and educational examples |
| `signals` | Signal IDs, lifecycle, idempotency |
| `risk` | Position sizing and prop-firm rules |
| `backtest` | Fills, fees, slippage, latency, metrics, walk-forward |
| `journal` | Trade journal |
| `persistence` | Data access layer and migrations |
| `notify` | Telegram delivery and control commands |
| `execution` | Optional paper and testnet orders, live-execution guard (off by default) |
| `api` | FastAPI service |
| `dashboard` | Streamlit dashboard |
| `app` | CLI, settings, health, logging |
