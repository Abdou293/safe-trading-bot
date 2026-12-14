# Decision log

Each entry records a decision approved by the project lead and the trade-off accepted.

## 2026-12-05 - Project baseline

Options and trade-offs were proposed, then approved by the project lead.

| # | Decision | Trade-off accepted |
|---|---|---|
| 1 | Develop inside the WSL2 filesystem | Less convenient from Windows tools, but faster and close to Linux hosting |
| 2 | `uv` with Python 3.12, supporting 3.11+ | Not the newest Python, to avoid library compatibility problems |
| 3 | Streamlit dashboard on top of the service layer; FastAPI for API and health | Less custom UI than a separate frontend, much less complexity |
| 4 | `python-telegram-bot` | - |
| 5 | SQLite through SQLAlchemy 2 with Alembic migrations | More setup than raw SQL, easier move to PostgreSQL |
| 6 | YAML configuration validated by pydantic; Telegram overrides stored in the database | Two configuration layers to document |
| 7 | Binance first, then Bybit, using public USDT perpetual market data | Funding costs must be modelled or stated as a limitation |
| 8 | If delivery of a signal is uncertain after a crash, do not resend; alert the user | A rare signal may be replaced by an alert, in exchange for no duplicates |
| 9 | Private repository until publishing; secret scan before every push | - |
| 10 | Personal portfolio material stays in a git-ignored folder | - |

## 2026-12-05 - Data layer, engine and strategies

Options and trade-offs were proposed; the project lead approved them and added the
requirements in the last column.

| # | Decision | Trade-off accepted | Requirements added by the project lead |
|---|---|---|---|
| 11 | Live data by REST polling through CCXT; adapter interface stays open for WebSocket | A few seconds of delay | Poll shortly after each close, use a candle only once confirmed closed by exchange time, respect rate limits |
| 12 | Strategies see a fixed window of the last N closed candles | Slower backtests; indicator values differ slightly from charting platforms | Window at least 5-10x the longest indicator period, configurable, documented in the README |
| 13 | On a data gap: backfill, otherwise warm up again before signalling | Opportunities may be missed after an outage | Health alert on detection and resolution; every late or suppressed signal journalled with a reason (`late`, `warm-up`, `gap`) |
| 14 | Entry reference is the signal candle close; backtests fill at the next open with slippage | No limit entries in the first version | Size from reference entry to stop; the reported fill is stored separately so slippage is visible |
| 15 | Opening range session start and time zone are configurable, default 00:00 UTC | - | IANA time zones for daylight saving, with tests on a New York transition day |
| 16 | `Decimal` for prices, sizes and P&L; `float` only inside indicators | One conversion boundary to maintain | Conversion kept in one tested place |

## 2026-12-05 - Backtester

Options and trade-offs were proposed, then approved by the project lead.

| # | Decision | Trade-off accepted |
|---|---|---|
| 17 | One sizing module (fixed risk % or fixed size) for backtest and live. Defaults: 10,000 USDT, 1% risk, notional capped at 3x equity | Trades below exchange minimums are skipped |
| 18 | Conservative fills: stop before target in the same candle, gap fills at the worse open, targets need one tick of trade-through, no entry if price already passed the stop or first target | Results may be slightly worse than reality |
| 19 | Manual execution delay modelled on 1-minute candles (60 s default; 0 s and 5 min compared) | More data and slower runs |
| 20 | Size split equally across targets, stop not moved, one open position per strategy and symbol | No trade management in the first version |
| 21 | Taker fee 0.05% per side and 0.02% slippage on market and stop orders, both configurable | Assumptions, not any account's actual fee schedule |
| 22 | Historical funding rates applied; otherwise a fixed 0.01% per 8 h charged as a cost | Funding is priced at the candle open, an approximation |
| 23 | Walk-forward 6 months selection / 2 months test, grids of at most 20 sets, ranked by average R with at least 30 trades, with overfitting warnings | Fewer parameter sets explored |
| 24 | Settings committed before results are seen; all strategies reported on 2024-12-01 to 2026-11-30; raw exchange data not published | Losing results are published |
| 25 | Research round 1: slower 4h strategies, hypotheses and pass criteria registered before any run, holdout 2021-01 to 2024-11 used once (docs/RESEARCH_PLAN.md) | May show again that there is no edge; results are published either way |
| 26 | Funding settlements enter the engine as their own event, from every data source and in recordings; a candle only sees payments settled strictly before its close | One more event type for adapters; the newest payment is used one candle late |

## 2026-12-05 - Signals, risk rules and persistence

Options and trade-offs were proposed, then approved by the project lead.

| # | Decision | Trade-off accepted |
|---|---|---|
| 27 | Signal ID from exchange, strategy, symbol, timeframe, candle close and direction, without parameters | A changed setting cannot revise a signal already produced |
| 28 | Follow-ups judged on 1-minute candles with the backtester's rules; "expired" means no valid entry | More data requests |
| 29 | Daily loss on equity; a signal whose stop would break the limit is blocked, not shrunk | Some signals are missed close to the limit |
| 30 | Static, end-of-day trailing and intraday trailing drawdown, optionally locked at the initial balance | More settings to match to a firm's definition |
| 31 | Warn at 80% of a limit; the daily lock ends with the day, a drawdown lock only by manual reset | A breached account stays blocked until someone acts |
| 32 | Position size cap reduces the size; trades per day and hours block; consistency and payout never block | - |
| 33 | Unreported trades are judged pessimistically: risk reserved, market stops counted as losses, targets not counted | May block without need until the user reports |
| 34 | One signal, sized and judged separately for each account | - |
| 35 | After a restart missed candles are journalled as `late`; missed stops and targets are sent marked delayed | - |
| 36 | `/pause` stops new signals; `/kill` also stops follow-ups and is lifted only by a local command | Follow-ups of open trades stop after a kill |

## 2026-12-05 - Telegram, journal, dashboard and demo

Options and trade-offs were proposed, then approved by the project lead.

| # | Decision | Trade-off accepted |
|---|---|---|
| 37 | Delivered in two parts: Telegram and journal first, then dashboard and demo mode | One more review stop |
| 38 | `python-telegram-bot` with long polling; bot and signals in one process, English messages | No public web address needed |
| 39 | Commands only from the configured chat, in private; `/kill` acts at once; no unkill or reset over Telegram | Lifting a kill needs access to the host |
| 40 | Trades reported with `/fill`, `/exit`, `/skip`, `/note`, a Skip button, and short signal ID prefixes | - |
| 41 | `/toggle` acts at once; `/set` is validated, stored, and restarts the engine within seconds | Candles missed during the restart count as late |
| 42 | Journal with notes and locally stored screenshots; CSV export | Screenshots are not backed up elsewhere |
| 43 | Local Streamlit dashboard that can record trades and pause, but not kill or change settings; own results and market outcomes shown separately | - |
| 44 | A small read-only FastAPI health endpoint | One more process |
| 45 | Demo mode runs on clearly labelled synthetic data, because raw exchange data is not published | The demo is not market history |
| 46 | Public demo on free hosting, read-only; the real bot runs on the user's machine | It stops while the machine sleeps, then recovers |

### Implementation choices accepted at the end-of-phase review

- A candle received more than 60 seconds after its close cannot produce a fresh signal
  (configurable).
- The opening range strategy uses a one-session window, because it has no recursive
  indicators.
- Stops and targets are rounded conservatively: risk is never understated and reward never
  overstated.
- Start-up history only warms up strategies and is not evaluated. Restart recovery must
  still journal signals missed during downtime as `late`.
- No new signal while an earlier one of the same strategy, symbol and timeframe is still in
  the market and not skipped or closed by every account.
- Account percentages are of the initial balance; the position size cap is a notional value
  in USDT.
- A signal not delivered before its entry window ends is dropped with a notice and its
  reserved risk released.
- An assumed loss includes estimated fees, not slippage or funding.
- The kill switch also cancels queued risk warnings; health alerts are still delivered.

### Telegram and journal choices accepted at review (2026-12-07)

- The Skip button applies to every account that has not reported on the signal.
- A message Telegram rejects as invalid is dropped with an alert, so it cannot block later
  messages.
- A command sent while the bot was offline runs when it returns, if Telegram still holds it.
- A command interrupted by a crash is not run again; losing it is preferred to recording a
  trade twice.
- Connecting a real bot is postponed. Telegram has only been tested against fakes and must
  be tried live before publishing.

### Dashboard and demo choices accepted at review (2026-12-09)

- The dashboard offers Pause and Resume only. It cannot lift the kill switch, reset an
  account or change settings; those stay out of any web surface.
- The dashboard has no password and binds to 127.0.0.1, so it is reachable only from this
  computer. Public hosting only ever serves the synthetic demo, read-only.
- The demo has its own settings (two illustrative accounts, three days of synthetic data,
  one candle left out on purpose) and is built on first start instead of being committed.
- Demo data is synthetic and labelled so; losing results are shown as they are.

### Execution decisions (approved 2026-12-14)

- Modes are `off` (default), `paper` and `testnet`. There is no live mode; asking for one
  stops the program at start-up.
- Testnet keys only, trade-only, placed in `.env` by the user.
- Only signals that passed the risk rules are executed, respecting venue precision and
  minimum sizes. The kill switch stops execution and cancels waiting orders.
- Client order IDs are derived from the signal ID, so nothing is sent twice.
- Only order placing, querying and cancelling; no funds-moving code.
- Paper and testnet results are labelled with their source and kept apart from reports.

### Execution implementation choices accepted at review (2026-12-14)

- Testnet venue is Bybit: the library no longer supports the Binance futures testnet.
- One account is followed (`execution.account`); one position per symbol.
- The kill switch keeps protective stops of open positions and cancels only waiting entries.
- A position without a stop is closed at market.
- An unconfirmed entry is not sent again; unconfirmed protective orders are.
- A key with any wallet permission is refused.

### Publishing (approved 2026-12-14)

- Publish before a live Telegram test. The README states that Telegram and the testnet
  adapter have only been tested against fakes.
