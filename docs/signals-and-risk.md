# Signals, accounts and risk rules

Live signal mode reads public market data and produces messages. **It places no orders.**
Messages are printed to the console, or delivered and controlled through
[Telegram](telegram.md) with `signals --telegram`.

```bash
uv run python -m tradingbot.app.cli signals
uv run python -m tradingbot.app.cli control status      # also: pause, resume, kill, unkill
uv run python -m tradingbot.app.cli control reset-account --account eval-10k
```

Accounts are configured under `accounts:` in `config/strategies.example.yaml`.

## A signal

```text
SIGNAL <id>
LONG BTC/USDT:USDT 15m (sma_crossover)
Entry (reference): ...
Stop: ...
Targets: ..., ...
Candle closed: ... UTC
Entry valid until: ... UTC
Why: ...
[eval-10k] size: ...
Not financial advice. Trading can lose money.
```

- The ID is derived from the exchange, strategy, symbol, timeframe, candle close and
  direction. Parameters are left out, so changing a setting never repeats a signal.
- While an earlier signal of the same strategy, symbol and timeframe is still in the market
  and not skipped or closed by every account, a new one is only journalled
  (`signal-active`), as the backtest allows one position there.
- Follow-ups (target reached, stop reached, expired) are judged on 1-minute candles with
  the backtester's fill rules. They describe the market, not your account.

## Delivery is at most once

A message is stored in the same transaction as the change that caused it, marked
`sending`, delivered, then marked `sent`.

| Situation | What happens |
|---|---|
| The sender is certain nothing arrived | Retried later, in order |
| Crash while sending, or unclear error | Never resent; an alert asks you to check |
| A signal still undelivered when its entry window ends | Dropped, with a notice; its reserved risk is released |

## After a restart

The window of each strategy is rebuilt from history. Candles that closed while the process
was down are evaluated as `late`: ideas are journalled, not sent. Stops and targets reached
meanwhile are sent and marked `[delayed]`.

## What the account knows

You place orders by hand, so the tracker works with reports and pessimistic assumptions.

| Situation | Counted as |
|---|---|
| Signal sent, nothing reported | Its risk is reserved; it counts as a trade of the day |
| The market reached the stop, no exit reported | A loss at the stop, with estimated fees |
| The market reached targets, no exit reported | No profit |
| Open and unreported | Losses at the latest price only |
| You report `skipped` | Nothing; locks that rested on assumptions are judged again |

## Rules

Percentages are of the initial balance.

| Setting | Warns | Blocks |
|---|---|---|
| `daily_loss_limit_percent` | at `warn_at_percent` of the limit | when reached, until the next day; also a signal whose stop, together with open risk, would exceed it |
| `max_drawdown` (`static`, `trailing-eod`, `trailing-intraday`, `lock_at_initial`) | at `warn_at_percent` | when reached, until a local account reset; also a signal that could reach it |
| `max_position_notional` | - | reduces the size; blocks only if the reduced size is below exchange minimums |
| `max_trades_per_day` | at `warn_at_percent` of the number | when used up |
| `trading_hours` (IANA zone) | - | outside the windows |
| `consistency_max_day_percent` | when the best day nears or exceeds that share of profit | never; affects payout eligibility |
| `profit_target_percent`, `min_trading_days` | - | never; payout progress only |

The day starts at `day_reset` in `day_timezone`.

## Pause and kill switch

- `pause`: no new signals, follow-ups continue; `resume` lifts it. Both survive restarts.
- `kill`: no new signals and no follow-ups, queued messages are cancelled, health alerts
  still arrive. Only `unkill` on the host lifts it. Open positions are not touched.

## Limitations

- Prices are 1-minute closes: a breach or equity peak inside a candle is not seen.
- Firms define these rules differently. Check yours; this tracker can disagree with it.
- Funding payments and slippage are not part of account estimates. Report real exits and
  fees to correct them.
- A fill reported for a signal that had already expired is valued at market prices, but
  its stop is no longer watched.
- A failed delivery is retried when the next market event arrives.
- Run only one signal process per database.
