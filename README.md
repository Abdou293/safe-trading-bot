# Safe Trading Bot Framework

A signal-first trading framework: run strategies, receive clear signals, place trades
yourself, keep a journal and stay inside prop-firm style risk limits.

**Status:** early development. The data layer, engine and example strategies work.
Backtesting, risk rules, Telegram, the journal and the dashboard are not built yet.

## Strategies

Three **educational examples** are included: SMA crossover, RSI mean reversion and
opening range breakout. They are not designed or claimed to be profitable. Enable and
tune them per symbol in a copy of `config/strategies.example.yaml`.

### Warm-up window, and why values can differ from your charting platform

A strategy always sees a **fixed window of the last N closed candles** and recomputes its
indicators from that window. N is the longest indicator period times `warmup_multiplier`
(default 10, minimum 5).

Recursive indicators such as EMA, RSI and ATR depend on their whole past. A charting
platform usually starts them much further back, and may seed them differently, so values
here **can differ slightly**. A longer window narrows the difference but costs speed. The
benefit is that backtest, live signals and a restarted process compute from exactly the
same input. Data from another exchange or feed also produces different values.

The opening range breakout uses a window that covers one session instead. Its session
start is a local time in an IANA zone, so daylight saving changes are handled.

### Signals that are held back

| Reason | Meaning |
|---|---|
| `warm-up` | The window is not full yet |
| `gap` | Rebuilding the window after missing data that could not be recovered |
| `late` | The candle was backfilled, or arrived too long after its close |

## Try it (synthetic data, no keys)

```bash
uv run python -m tradingbot.app.cli demo
```

## Current limitations

- Live data uses REST polling, so there is a delay of a few seconds after each close.
- Markets with session breaks (for example futures) are not supported yet: every break
  looks like a data gap.
- Public market data only; USDT linear perpetuals on Binance and Bybit.

## Disclaimer

This project is a software engineering and risk control showcase. It is **not financial
advice** and makes **no promise of profit**. Past performance does not predict future
results. Trading can lose money. Real-money execution is out of scope.

## Development setup (Linux / WSL2)

Requires [uv](https://docs.astral.sh/uv/) and [gitleaks](https://github.com/gitleaks/gitleaks).

```bash
uv sync
uv run pre-commit install
uv run pytest
```

Before every push, the whole folder and Git history are scanned for secrets:

```bash
./scripts/secret_scan.sh
```

## License

MIT, see [LICENSE](LICENSE).
