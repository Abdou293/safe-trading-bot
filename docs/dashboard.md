# Dashboard, demo mode and health check

> Not financial advice. Past performance does not predict future results. Trading can lose
> money.

## Demo (no keys, no network, no real data)

```bash
uv run python -m tradingbot.app.cli dashboard --demo
```

Then open <http://localhost:8501>. The first start builds `data/demo/demo.db`, which takes a
few minutes; later starts are immediate. Delete the file to rebuild it.

The demo prices are a **synthetic random walk** and the trade reports come from a
**simulated** person who takes some signals, skips some and forgets the rest. Signals, risk
rules, blocks and follow-ups are produced by the same code as in live mode. One candle is
left out on purpose, so that the data gap handling is visible. The random seed is fixed and
was not chosen for its results. The demo view is read-only.

The "Backtests" tab is different: it shows the committed report on public historical data.

## Your own data

Run the signal process (see [telegram.md](telegram.md) or the README), then in a second
terminal:

```bash
uv run python -m tradingbot.app.cli dashboard
```

| Tab | Content |
|---|---|
| Today | Signals of the current UTC day, including blocked and suppressed ones |
| Journal | Open and finished trades, CSV download |
| Performance | Realised balance per account, your reported results, market outcomes |
| Risk rules | Each rule per account with its current value and state |
| Backtests | The committed backtest report, losses included |
| Health | Last price per series, undelivered messages, data problems, pause and resume |
| Record a trade | Fill, exit, skip, note, screenshot |

**Reported results** and **market outcomes** are deliberately separate. A signal reaching
its target says nothing about your account until you report an exit.

## Security model

- The dashboard has **no password**. The command binds it to `127.0.0.1`, so only this
  computer can reach it. Do not expose it to a network.
- It can record trades, pause and resume. It cannot use or lift the kill switch, reset an
  account or change strategy settings.
- Uploaded screenshots must be PNG or JPEG by content, and are stored next to the database.
- `streamlit_app.py` is the entry point for a **public** demo. It only ever opens the
  synthetic database, read-only.

## Health endpoint

```bash
uv run python -m tradingbot.app.cli health-api
```

`GET http://localhost:8000/health` answers `200` when prices are current, and `503` when
they are stale or there is no data. It reports series freshness, pause and kill state and
counts of undelivered messages. It shows no balances, trades or signals and changes nothing.
