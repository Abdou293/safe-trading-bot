# Backtest report

> This is a software engineering demonstration. It is **not financial advice** and makes **no promise of profit**. The strategies are educational examples. Past performance does not predict future results. Trading can lose money.

- Period: 2024-12-01 to 2026-11-30 (UTC)
- Data: binance USDT perpetuals, public REST API through CCXT; retrieved 2026-12-05T13:03:39+00:00
- Code and settings revision: `4ea0a79`
- **2 of 6 runs lose money with default parameters; 2 of 6 lose money out of sample.**

## Default parameters, whole period

| Strategy | Symbol | TF | Trades | Return % | Max DD % | Win % | Profit factor | Avg R | Exposure % | Sharpe-like |
|---|---|---|---|---|---|---|---|---|---|---|
| donchian_breakout | BTCUSDT | 4h | 88 | -1.16 | 11.98 | 36.4 | 0.98 | 0.000 | 77.2 | 0.00 |
| trend_pullback | BTCUSDT | 4h | 67 | -12.82 | 16.59 | 32.8 | 0.71 | -0.197 | 69.4 | -0.71 |
| funding_extreme | BTCUSDT | 4h | 1 | 0.50 | 1.64 | 100.0 | n/a | 0.508 | 1.4 | 0.19 |
| donchian_breakout | ETHUSDT | 4h | 90 | 15.92 | 10.47 | 37.8 | 1.25 | 0.179 | 80.3 | 0.74 |
| trend_pullback | ETHUSDT | 4h | 61 | 17.22 | 6.26 | 41.0 | 1.44 | 0.276 | 69.4 | 0.91 |
| funding_extreme | ETHUSDT | 4h | 0 | 0.00 | 0.00 | n/a | n/a | n/a | 0.0 | n/a |

## Walk-forward, out-of-sample periods only

| Strategy | Symbol | TF | Trades | Return % | Max DD % | Win % | Profit factor | Avg R | Exposure % | Sharpe-like |
|---|---|---|---|---|---|---|---|---|---|---|
| donchian_breakout | BTCUSDT | 4h | 29 | 4.32 | 10.17 | 34.5 | 1.22 | 0.163 | 71.1 | 0.45 |
| trend_pullback | BTCUSDT | 4h | 41 | -2.74 | 10.69 | 31.7 | 0.90 | -0.057 | 67.5 | -0.23 |
| funding_extreme | BTCUSDT | 4h | 0 | 0.00 | 0.00 | n/a | n/a | n/a | 0.0 | n/a |
| donchian_breakout | ETHUSDT | 4h | 41 | -2.44 | 10.06 | 26.8 | 0.92 | -0.044 | 71.8 | -0.19 |
| trend_pullback | ETHUSDT | 4h | 35 | 5.35 | 9.78 | 40.0 | 1.26 | 0.162 | 68.1 | 0.63 |
| funding_extreme | ETHUSDT | 4h | 0 | 0.00 | 0.00 | n/a | n/a | n/a | 0.0 | n/a |

## Pre-registered pass criteria

Judged on the walk-forward results. A strategy passes only if every symbol passes.

| Strategy | Symbol | TF | Result |
|---|---|---|---|
| donchian_breakout | BTCUSDT | 4h | pass |
| trend_pullback | BTCUSDT | 4h | FAIL: net result not above zero |
| funding_extreme | BTCUSDT | 4h | FAIL: net result not above zero |
| donchian_breakout | ETHUSDT | 4h | FAIL: net result not above zero |
| trend_pullback | ETHUSDT | 4h | pass |
| funding_extreme | ETHUSDT | 4h | FAIL: net result not above zero |

- **donchian_breakout: FAILED**
- **trend_pullback: FAILED**
- **funding_extreme: FAILED**

## Assumptions

| Assumption | Value |
|---|---|
| Account | 10000 USDT per run, runs are independent |
| Sizing | 1% of equity at risk, notional <= 3x |
| Taker fee | 0.0500% per side, entries, stops and targets |
| Slippage | 0.0200% on market entries and stops |
| Manual delay | 60 s after the signal candle closes |
| Execution candles | 1m |
| Funding | BTCUSDT: historical, ETHUSDT: historical |
| Same candle | stop before target; targets need one tick of trade-through |
| Positions | one per strategy and symbol; size split equally across targets |

## Definitions

- **Max DD**: largest fall from a running equity peak, marked to market at each execution candle close while a position is open.
- **R**: net result of a trade divided by the risk planned from the reference entry to the stop.
- **Sharpe-like**: mean over standard deviation of daily marked-to-market returns, annualised with 365 days, zero risk-free rate.
- **Exposure**: share of execution candles with an open position.

## donchian_breakout - BTC/USDT:USDT 4h

Default parameters: `{'channel_period': 20, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](donchian_breakout-BTCUSDT-4h.png)

- Net result: -115.55 USDT after fees of 339.25 and a net funding cost of -14.87 (negative means funding was received)
- Signals skipped by the simulator: position-open: 207
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 0

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 88 | -0.69 | 11.91 | 0.006 |
| 60 | 88 | -1.16 | 11.98 | 0.000 |
| 300 | 88 | -1.09 | 11.78 | 0.000 |

### Walk-forward (12 months selection, 3 months test, 13 parameter sets)

Average R in sample: 0.259. Out of sample: 0.163 over 29 trades, return 4.32%, max drawdown 10.17%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | `{'channel_period': 40, 'atr_period': 14, 'atr_stop_multiple': 2.0, 'reward_multiples': [2.0, 4.0]}` | 0.061 | 10 | -0.088 |
| 2026-03-01 to 2026-05-31 | `{'channel_period': 40, 'atr_period': 14, 'atr_stop_multiple': 2.0, 'reward_multiples': [3.0, 6.0]}` | 0.281 | 6 | -0.562 |
| 2026-06-01 to 2026-08-31 | `{'channel_period': 40, 'atr_period': 14, 'atr_stop_multiple': 2.0, 'reward_multiples': [3.0, 6.0]}` | 0.371 | 7 | 1.044 |
| 2026-09-01 to 2026-11-30 | `{'channel_period': 20, 'atr_period': 14, 'atr_stop_multiple': 3.0, 'reward_multiples': [2.0, 4.0]}` | 0.467 | 6 | 0.276 |

## trend_pullback - BTC/USDT:USDT 4h

Default parameters: `{'pullback_period': 20, 'trend_period': 180, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](trend_pullback-BTCUSDT-4h.png)

- Net result: -1282.04 USDT after fees of 250.02 and a net funding cost of -5.56 (negative means funding was received)
- Signals skipped by the simulator: position-open: 220
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 0

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 67 | -12.62 | 16.44 | -0.194 |
| 60 | 67 | -12.82 | 16.59 | -0.197 |
| 300 | 67 | -12.56 | 16.38 | -0.193 |

### Walk-forward (12 months selection, 3 months test, 18 parameter sets)

> **OVERFITTING WARNING: profitable in sample, losing out of sample.**

Average R in sample: 0.180. Out of sample: -0.057 over 41 trades, return -2.74%, max drawdown 10.69%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | `{'pullback_period': 40, 'trend_period': 360, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.257 | 7 | -0.121 |
| 2026-03-01 to 2026-05-31 | `{'pullback_period': 40, 'trend_period': 180, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.335 | 10 | -0.206 |
| 2026-06-01 to 2026-08-31 | `{'pullback_period': 10, 'trend_period': 180, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.088 | 15 | -0.155 |
| 2026-09-01 to 2026-11-30 | `{'pullback_period': 10, 'trend_period': 360, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.103 | 9 | 0.324 |

## funding_extreme - BTC/USDT:USDT 4h

Default parameters: `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](funding_extreme-BTCUSDT-4h.png)

- Net result: 50.40 USDT after fees of 2.72 and a net funding cost of -5.33 (negative means funding was received)
- Signals skipped by the simulator: none
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 0

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 1 | 0.46 | 1.64 | 0.462 |
| 60 | 1 | 0.50 | 1.64 | 0.508 |
| 300 | 1 | 0.56 | 1.64 | 0.565 |

### Walk-forward (12 months selection, 3 months test, 6 parameter sets)

> **INSUFFICIENT SAMPLE: only 0 out-of-sample trades (minimum 20).**
>
> **4 of 4 folds had no parameter set with 20 training trades; the default set was used.**

Average R in sample: 0.508. Out of sample: n/a over 0 trades, return 0.00%, max drawdown 0.00%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | 0.508 | 0 | n/a |
| 2026-03-01 to 2026-05-31 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | n/a | 0 | n/a |
| 2026-06-01 to 2026-08-31 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | n/a | 0 | n/a |
| 2026-09-01 to 2026-11-30 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | n/a | 0 | n/a |

## donchian_breakout - ETH/USDT:USDT 4h

Default parameters: `{'channel_period': 20, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](donchian_breakout-ETHUSDT-4h.png)

- Net result: 1591.95 USDT after fees of 261.31 and a net funding cost of 39.85 (negative means funding was received)
- Signals skipped by the simulator: position-open: 183
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 0

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 90 | 16.19 | 10.41 | 0.181 |
| 60 | 90 | 15.92 | 10.47 | 0.179 |
| 300 | 90 | 15.12 | 10.30 | 0.171 |

### Walk-forward (12 months selection, 3 months test, 13 parameter sets)

> **OVERFITTING WARNING: profitable in sample, losing out of sample.**

Average R in sample: 0.561. Out of sample: -0.044 over 41 trades, return -2.44%, max drawdown 10.06%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | `{'channel_period': 40, 'atr_period': 14, 'atr_stop_multiple': 2.0, 'reward_multiples': [3.0, 6.0]}` | 0.813 | 8 | 0.179 |
| 2026-03-01 to 2026-05-31 | `{'channel_period': 20, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.593 | 16 | -0.369 |
| 2026-06-01 to 2026-08-31 | `{'channel_period': 60, 'atr_period': 14, 'atr_stop_multiple': 2.0, 'reward_multiples': [2.0, 4.0]}` | 0.369 | 6 | 1.471 |
| 2026-09-01 to 2026-11-30 | `{'channel_period': 40, 'atr_period': 14, 'atr_stop_multiple': 2.0, 'reward_multiples': [3.0, 6.0]}` | 0.515 | 11 | -0.560 |

## trend_pullback - ETH/USDT:USDT 4h

Default parameters: `{'pullback_period': 20, 'trend_period': 180, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](trend_pullback-ETHUSDT-4h.png)

- Net result: 1722.13 USDT after fees of 159.22 and a net funding cost of 12.76 (negative means funding was received)
- Signals skipped by the simulator: position-open: 231
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 0

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 61 | 17.27 | 6.25 | 0.277 |
| 60 | 61 | 17.22 | 6.26 | 0.276 |
| 300 | 61 | 17.39 | 6.13 | 0.278 |

### Walk-forward (12 months selection, 3 months test, 18 parameter sets)

> **OVERFITTING WARNING: out-of-sample average R is less than half of in-sample.**

Average R in sample: 0.455. Out of sample: 0.162 over 35 trades, return 5.35%, max drawdown 9.78%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | `{'pullback_period': 40, 'trend_period': 180, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.418 | 8 | 0.270 |
| 2026-03-01 to 2026-05-31 | `{'pullback_period': 40, 'trend_period': 180, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.415 | 10 | -0.607 |
| 2026-06-01 to 2026-08-31 | `{'pullback_period': 10, 'trend_period': 360, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.588 | 6 | 0.766 |
| 2026-09-01 to 2026-11-30 | `{'pullback_period': 10, 'trend_period': 360, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.403 | 11 | 0.452 |

## funding_extreme - ETH/USDT:USDT 4h

Default parameters: `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](funding_extreme-ETHUSDT-4h.png)

- Net result: 0.00 USDT after fees of 0.00 and a net funding cost of 0.00 (negative means funding was received)
- Signals skipped by the simulator: none
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 0

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 0 | 0.00 | 0.00 | n/a |
| 60 | 0 | 0.00 | 0.00 | n/a |
| 300 | 0 | 0.00 | 0.00 | n/a |

### Walk-forward (12 months selection, 3 months test, 6 parameter sets)

> **INSUFFICIENT SAMPLE: only 0 out-of-sample trades (minimum 20).**
>
> **4 of 4 folds had no parameter set with 20 training trades; the default set was used.**

Average R in sample: n/a. Out of sample: n/a over 0 trades, return 0.00%, max drawdown 0.00%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | n/a | 0 | n/a |
| 2026-03-01 to 2026-05-31 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | n/a | 0 | n/a |
| 2026-06-01 to 2026-08-31 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | n/a | 0 | n/a |
| 2026-09-01 to 2026-11-30 | `{'threshold': '0.0005', 'atr_period': 14, 'atr_stop_multiple': 2.0}` (default) | n/a | 0 | n/a |

## Limitations

- Candle data cannot show the order of prices inside a candle, queue position or order book depth.
- Fees and slippage are assumptions, not a measured account. Funding is valued at the candle open rather than the mark price.
- A human trader may miss signals, hesitate or deviate from them.
- Each run has its own account; combined portfolio risk is not modelled.
- Two symbols over one period are a small sample. Results can differ elsewhere.

## Data files

| File | Rows | SHA-256 |
|---|---|---|
| BTCUSDT-1m.csv | 1488960 | `7b5abf8b1fa6f9b9d8c758cdb7e340d9110a5ff9b9af71ed93eedf9b2ef72e30` |
| BTCUSDT-4h.csv | 6204 | `74d276a56a45b9ebb0c41a4c02b1306a8d0438d551d9d4c10faaf9676ebdb804` |
| BTCUSDT-funding.csv | 3102 | `7cc19870e17d12a665ef410c1929ac48097687b4184057df137527626b9be971` |
| ETHUSDT-1m.csv | 1488960 | `ff8d76c8324b5191d9f75e3c1e0803f986b389cd60fde900d23ce8a8165875a7` |
| ETHUSDT-4h.csv | 6204 | `febacf40cbb3fbb1aac98b5a48be746fc43bae0c82ac3061fa221fde7d373a35` |
| ETHUSDT-funding.csv | 3102 | `a751a2beb530ca1efd9ab7545413022fe3b3dbf1a15fb27fd8f703af66ff7e4e` |
