# Safe Trading Bot Framework

A signal-first trading framework: it runs strategies, sends clear signals, checks them against
prop-firm style risk limits, keeps a trade journal and lets you place the trades yourself.

> **Not financial advice. No promise of profit.** Past performance does not predict future
> results. Trading can lose money. The included strategies are educational examples, and
> **in backtests they lose money** (see [the report](#backtest-results)). This project is a
> showcase of software engineering and risk control.

![Today's signals, including blocked ones with the reason](docs/screenshots/today.png)

*All screenshots show demo mode: synthetic prices and simulated trade reports.*

## The problem

A trader on a funded or evaluation account can lose it by breaking a rule, not only by being
wrong about the market. Signal scripts usually ignore that, repeat or lose messages after a
restart, and come with backtests that look better than reality. This framework treats those
as the main problems:

- every signal is checked against the limits of each account before it is sent;
- a signal is never sent twice, also across restarts and crashes;
- backtest and live mode share one engine, and tests check that they agree;
- what it does not know, it assumes pessimistically and says so.

## Features

| Area | What it does |
|---|---|
| Data | Public Binance and Bybit USDT perpetual data, CSV and simulated sources; [adding an adapter](docs/adding-an-adapter.md) |
| Strategies | Enabled and tuned per symbol in YAML |
| Signals | ID, direction, entry, stop, targets, size, timeframe and strategy, with follow-ups |
| Risk rules | Daily loss, static or trailing drawdown, position size, trades per day, hours, consistency, payout progress |
| Journal | Every signal taken, skipped, blocked or suppressed, with the reason; R, notes, screenshots, CSV |
| Control | Telegram commands from one chat only; pause and kill switch persist |
| Dashboard | Today, journal, balance curve, risk rules, backtests, health |
| Execution | **Off by default.** Optional paper orders or exchange testnet. No live mode |

## Architecture

```mermaid
flowchart LR
    A[Data adapters<br/>Binance, Bybit, CSV, simulated] --> E[Engine]
    E --> S[Strategies]
    E --> O{Mode}
    O -->|backtest| B[Fill simulator<br/>and report]
    O -->|live signals| V[Signal service<br/>and risk rules]
    V --> D[(Database)]
    D --> T[Telegram or console]
    D --> W[Dashboard and health API]
    D -.->|optional| X[Paper or testnet orders]
    C[Telegram commands] --> D
```

The engine takes time from the events it receives, never from the system clock. More detail:
[architecture](docs/architecture.md).

## Event flow

```mermaid
sequenceDiagram
    participant Data
    participant Engine
    participant Service as Signal service
    participant DB as Database
    participant Chat as Telegram
    Data->>Engine: closed candle
    Engine->>Service: signal candidate
    Service->>Service: judge each account's limits
    Service->>DB: one transaction: signal, reserved risk, journal, outbox, position
    DB->>Chat: deliver, marked "sending" first
    Data->>Service: 1-minute candles
    Service->>DB: target or stop reached, follow-up queued
    Chat->>DB: /fill, /exit, /skip
```

## Signal and risk rule examples

A message from demo mode (synthetic prices), where one account takes the signal and the
other is outside its trading hours:

```text
SIGNAL 76a66c86a0141da2
SHORT BTC/USDT:USDT 5m (sma_crossover)
Entry (reference): 60318.1
Stop: 60656.9
Targets: 59979.3, 59640.5
Candle closed: 2026-03-02 00:10 UTC
Entry valid until: 2026-03-02 00:25 UTC
Why: fast SMA crossed below slow SMA
[eval-10k] BLOCKED: outside-trading-hours
[tight-5k] size: 0.147
Not financial advice. Trading can lose money.
```

```text
[eval-10k] Warning: 4 of 5 trades used today.
[tight-5k] Signal c128c52fe9f2736b blocked: max-trades-per-day. Further blocks for this
reason today are only journalled.
```

An account is described in YAML. The numbers are illustrative: copy your firm's own rules
and check how it defines them.

```yaml
accounts:
  - name: eval-10k
    initial_balance: "10000"
    sizing: { mode: risk-percent, risk_percent: "0.5", max_leverage: "3" }
    daily_loss_limit_percent: 5
    max_drawdown: { mode: trailing-eod, limit_percent: 10, lock_at_initial: true }
    max_trades_per_day: 5
    warn_at_percent: 80
```

Trades are placed by hand, so the tracker does not know what you did until you report it.
Until then the risk of a signal stays reserved, a stop reached in the market counts as a
loss, and a target never counts as profit. Details: [signals and risk](docs/signals-and-risk.md).

![Risk rules per account](docs/screenshots/risk-rules.png)

## Backtest and live parity

Signals in a backtest come from the same engine as live signals; the simulator only consumes
them. A strategy always sees a **fixed window of the last N closed candles** (the longest
indicator period times `warmup_multiplier`, default 10, minimum 5), so a backtest, a live
run and a restarted process compute from the same input. Indicators such as EMA, RSI and ATR
can therefore differ slightly from a charting platform.

`tests/unit/test_parity.py` records a live polling session with delays, an outage and missing
data, replays the file through the backtester and requires identical outputs. A second test
requires a fault-free live session to match a plain historical backtest.

| Reason a signal is held back | Meaning |
|---|---|
| `warm-up` | The window is not full yet |
| `gap` | Rebuilding the window after missing data that could not be recovered |
| `late` | The candle was backfilled, or arrived too long after its close |

## Backtest results

**No edge was found.** All three example strategies lose money on BTC and ETH USDT
perpetuals, December 2024 to November 2026, after fees, slippage, funding and a 60 second
manual delay.

| Strategy | Symbol | Default parameters, return % | Walk-forward out of sample, return % |
|---|---|---|---|
| SMA crossover (15m) | BTC | -88.80 | -89.15 |
| SMA crossover (15m) | ETH | -86.88 | -81.51 |
| RSI mean reversion (15m) | BTC | -94.42 | -60.22 |
| RSI mean reversion (15m) | ETH | -87.52 | -42.39 |
| Opening range breakout (5m) | BTC | -93.26 | -80.94 |
| Opening range breakout (5m) | ETH | -87.95 | -71.85 |

- [Full report](docs/backtest-report/README.md): trades, drawdown, assumptions, delay
  comparison and walk-forward windows.
- A second, [pre-registered round](docs/RESEARCH_PLAN.md) with three slower strategies also
  produced **no strategy that passed** its criteria
  ([development report](docs/research-round-1/development/README.md)). The holdout data was
  therefore never downloaded or run.

Fills are conservative: the stop wins over a target in the same candle, a gap fills at the
worse price, a target needs a trade through it, and no entry is taken if price has already
passed the stop or the first target.

![Backtest tables in the dashboard](docs/screenshots/backtests.png)

## Setup

Requires Linux, macOS or WSL2, [uv](https://docs.astral.sh/uv/) and, for development,
[gitleaks](https://github.com/gitleaks/gitleaks).

```bash
git clone https://github.com/Abdou293/safe-trading-bot.git
cd safe-trading-bot
uv sync
uv run python -m tradingbot.app.cli dashboard --demo   # no keys, synthetic data
```

The first demo start builds its data and takes a few minutes.

| To do this | Command |
|---|---|
| Engine demo in the console | `uv run python -m tradingbot.app.cli demo` |
| Live signals from public data | `uv run python -m tradingbot.app.cli signals` |
| The same with Telegram ([setup](docs/telegram.md)) | `uv run python -m tradingbot.app.cli signals --telegram` |
| Status, pause, kill switch | `uv run python -m tradingbot.app.cli control status` |
| Dashboard over your own data | `uv run python -m tradingbot.app.cli dashboard` |
| Health endpoint | `uv run python -m tradingbot.app.cli health-api` |
| Backtest on public data | `uv run python -m tradingbot.app.cli download --data data/runtime/binance`, then `backtest --data data/runtime/binance` |
| Paper or testnet orders | [execution](docs/execution.md) |

Settings start from `config/strategies.example.yaml`. More: [dashboard](docs/dashboard.md).

![Balance curve with reported and assumed results](docs/screenshots/performance.png)

## Security model

| Threat | Protection |
|---|---|
| Real money traded by mistake | No live mode; a config asking for one stops the program; testnet hosts are an allow-list |
| Funds moved | No withdrawal or transfer code (a test scans for it); a key with wallet permissions is refused |
| Secrets published | Secrets only in a git-ignored `.env`; gitleaks before every commit and, over the whole history, before every push |
| Stranger controls the bot | Commands accepted only from one private chat; others ignored and logged |
| Kill switch undone remotely | Only a local command on the host lifts it |
| Web page abused | Dashboard and health API bind to 127.0.0.1; the public demo is read-only synthetic data |
| Duplicate signal or order | IDs derived from the signal; stored before sending; uncertain deliveries are not resent |
| Silent data loss | Gap and stale feed detection, health alerts, restart recovery |

The dashboard has **no password**. Do not expose it to a network.

## Limitations and risks

- Live data uses REST polling, so signals arrive a few seconds after each candle closes.
- The process must be running; while the machine sleeps, nothing is sent.
- **Telegram and the testnet adapter have only been tested against fakes.** Try both yourself
  before relying on them.
- Risk rules are a model. Firms define drawdown and daily loss differently, and the tracker
  only knows reported trades. Your firm's numbers are the ones that count.
- A position is not protected by this software when you place trades by hand.
- Paper fills ignore order book depth and partial fills; testnet prices differ from the
  real market.
- Markets with session breaks (for example futures) are not supported yet.
- USDT linear perpetuals on Binance and Bybit only.

## How I built it

I led this project: I defined the requirements, made the architecture and risk decisions,
set the testing and security standards and reviewed and validated each phase, with the code
written by an AI coding assistant under my direction. Every decision and its trade-off is in
the [decision log](docs/DECISIONS.md). Four that shaped the result:

1. **Never trade real money.** Signal-first, with execution off by default, testnet only and
   a program that refuses to start in live mode. It costs convenience and removes the worst
   failure.
2. **Silence over a doubtful signal.** I required that after a data gap the system
   backfills or warms up again, raises a health alert and journals every suppressed signal
   with its reason. Opportunities can be missed after an outage.
3. **Prefer a missed message to a duplicate.** If delivery is uncertain after a crash it is
   not resent and an alert asks me to check, because a repeated signal can double a position.
4. **Publish the losing results.** Settings were committed before real results were seen, and
   a second research round had its pass criteria registered in advance. Nothing passed, and
   the report says so.

## Development

```bash
uv run pre-commit install
uv run pytest
./scripts/secret_scan.sh
```

The tests cover signal idempotency across restarts, backtest and live parity, every risk
rule (warning and block), gap detection, the kill switch and the refusal to start live
execution. See the [security checklist](docs/security-checklist.md).

## License

[MIT](LICENSE).
