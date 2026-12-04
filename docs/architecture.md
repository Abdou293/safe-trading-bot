# Architecture (planned)

```text
DataAdapter (CCXT / CSV / Simulated)
        |  closed candles + timestamps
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
| `execution` | Live-execution guard, paper and testnet only (off by default) |
| `api` | FastAPI service |
| `dashboard` | Streamlit dashboard |
| `app` | CLI, settings, health, logging |
