# Safe Trading Bot Framework

A signal-first trading framework: run strategies, receive clear signals, place trades
yourself, keep a journal and stay inside prop-firm style risk limits.

**Status:** early development. The data layer, engine, example strategies, backtester,
signal generation, account risk rules, restart recovery, Telegram control and the trade
journal work, and so do the web dashboard, demo mode and health check. Optional paper and
testnet execution is built and off by default; the testnet part has only been tested
against fakes.

## Strategies

Three **educational examples** are included: SMA crossover, RSI mean reversion and
opening range breakout. They are not designed or claimed to be profitable. Enable and
tune them per symbol in a copy of `config/strategies.example.yaml`.

Three slower examples (Donchian breakout, trend pullback, funding extreme) belong to a
[pre-registered research round](docs/RESEARCH_PLAN.md).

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
uv run python -m tradingbot.app.cli dashboard --demo   # web dashboard
uv run python -m tradingbot.app.cli demo               # engine output in the console
```

What the demo contains and how the dashboard is secured: [dashboard](docs/dashboard.md).

## Live signals and risk rules (public data, no keys)

```bash
uv run python -m tradingbot.app.cli signals
uv run python -m tradingbot.app.cli control status
```

Signals are stored and delivered at most once, followed in the market, and checked against
per-account prop-firm style limits with a pause and a kill switch. Rules, assumptions and
limitations: [signals and risk](docs/signals-and-risk.md). Delivery, commands and the
journal export: [Telegram](docs/telegram.md).

## Optional execution (off by default)

Signals that passed the risk rules can also be placed as simulated (paper) orders or on an
exchange testnet. There is no live mode, and the program refuses to start if asked for one:
[execution](docs/execution.md).

## Backtesting

```bash
# real public data (about two million rows; kept local, never committed)
uv run python -m tradingbot.app.cli download --data data/runtime/binance
uv run python -m tradingbot.app.cli backtest --data data/runtime/binance --out docs/backtest-report

# or SYNTHETIC data, without network access
uv run python -m tradingbot.app.cli synthesize --data data/runtime/synthetic
uv run python -m tradingbot.app.cli backtest --data data/runtime/synthetic
```

The plan in `config/backtest.yaml` (period, costs, parameter grids) was committed before
any result on real data was seen. Every run in it is reported, losing ones included.

- Signals come from the same engine as live mode; the simulator only consumes them.
- Fills are conservative: the stop wins over a target in the same candle, a gap fills at
  the worse price, a target needs a trade through it, and no entry is taken if price has
  already passed the stop or the first target.
- Manual execution delay, taker fees, slippage and funding are modelled.
- Walk-forward testing selects parameters on past data only and warns about overfitting.

### Results so far: no edge found

All three example strategies **lose money** on BTC and ETH USDT perpetuals (December 2024
to November 2026), with default parameters and in the walk-forward out-of-sample periods.
Full numbers, assumptions and limitations are in the
[backtest report](docs/backtest-report/README.md).

A second, pre-registered round with three slower strategies on 4h candles also found
**no strategy that passed** its criteria: see the
[research plan and outcome](docs/RESEARCH_PLAN.md) and its
[development report](docs/research-round-1/development/README.md).

### How backtest/live parity is checked

`tests/unit/test_parity.py` records a live polling session that contains delays, an
outage and missing data, replays the file through the backtester and requires identical
outputs. A second test requires a fault-free live session to match a plain historical
backtest of the same candles.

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
