# Research round 1: pre-registered plan

Written and committed **before** any of the strategies below was run on real data. The
three first examples all lost (see the [first backtest report](backtest-report/README.md)).
This round asks whether slower strategies, which pay far fewer fees, do better. It may well
end with "no". It is not a search for a good-looking equity curve and promises no profit.

## Data

| Sample | Period | Status when this was written |
|---|---|---|
| Development | 2024-12-01 to 2026-11-30 | Already seen through the first backtest |
| Holdout | 2021-01-01 to 2024-11-30 | No strategy of this project has been run on it |

Candles before a period only warm up indicators.

## Hypotheses

All use 4h candles on BTC and ETH USDT perpetuals, long and short, an ATR(14) stop and two
targets at 2R and 4R.

1. **Donchian breakout** (`donchian_breakout`): a close beyond the highest high or lowest
   low of the previous N candles, on the first such candle.
2. **Trend pullback** (`trend_pullback`): the close is on one side of a long EMA (about 30
   days) and crosses back over a short EMA in that direction.
3. **Funding extreme** (`funding_extreme`): go against the crowd when the last settled
   funding rate is at or above +T (short) or at or below -T (long), and the 4h candle
   closes in that direction. Default T = 0.0005; grid T in {0.0003, 0.0005, 0.001}, ATR stop
   multiple in {2, 3}. These rules were fixed in the first version of this plan. Feeding
   funding into the engine was approved and built afterwards, before this strategy was run;
   two details were fixed then: only a payment settled **strictly before** the candle close
   counts (never one settling at the same instant), and one older than 16 hours is ignored.

Defaults and grids are in `config/research-dev.yaml`.

## Method

- Same engine, simulator and cost assumptions as the first backtest.
- Walk-forward: 12 months selection, 3 months test, at least 20 trades to be selected.
- The indicator warm-up multiplier is 5 (the allowed minimum), so that long filters fit in
  the available history.

## Pass criteria

A strategy is judged on BTC **and** ETH, and must pass on both.

1. **Development gate:** walk-forward out-of-sample net result above zero after all costs,
   and maximum drawdown below 25%.
2. **Holdout:** only strategies that pass the gate are run on it, **once**, with the default
   parameters: net result above zero, at least 100 trades, maximum drawdown below 25%
   (`config/research-holdout.yaml`).

If nothing passes the gate, the holdout stays untouched. A failed holdout is final: no
parameter is changed and re-run on it.

Every run is reported, failed ones included.

## What would still be unproven after a pass

- Hypotheses were chosen knowing the broad history of crypto markets, including the holdout
  years, so the holdout is not perfectly blind.
- The holdout is older than the development sample.
- Development results are no longer fresh evidence.
- Only forward paper trading could add that evidence, and even then past performance does
  not predict future results.

## Outcome (added after the development run, nothing above was changed)

**No strategy passed the development gate, so the holdout was not downloaded or run.**
[Full development report](research-round-1/development/README.md).

| Strategy | BTC out of sample | ETH out of sample | Gate |
|---|---|---|---|
| Donchian breakout | +4.32% (29 trades) | -2.44% (41 trades) | failed |
| Trend pullback | -2.74% (41 trades) | +5.35% (35 trades) | failed |
| Funding extreme | no trades | no trades | failed |

- The two trend strategies lost far less than the first three examples, but neither works on
  both symbols. A rough 95% interval around each of their whole-period average R values
  includes zero, so these samples cannot tell a small edge from luck.
- The funding threshold fixed in advance was almost never reached: of 2190 payments per
  symbol in the period, one BTC payment and no ETH payment was at or beyond 0.0005. It was
  **not** lowered after seeing this.
