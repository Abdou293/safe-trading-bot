# Backtest report

> This is a software engineering demonstration. It is **not financial advice** and makes **no promise of profit**. The strategies are educational examples. Past performance does not predict future results. Trading can lose money.

- Period: 2024-12-01 to 2026-11-30 (UTC)
- Data: binance USDT perpetuals, public REST API through CCXT; retrieved 2026-12-05T02:15:36+00:00
- Code and settings revision: `dbe4a05`
- **6 of 6 runs lose money with default parameters; 6 of 6 lose money out of sample.**

## Default parameters, whole period

| Strategy | Symbol | TF | Trades | Return % | Max DD % | Win % | Profit factor | Avg R | Exposure % | Sharpe-like |
|---|---|---|---|---|---|---|---|---|---|---|
| sma_crossover | BTCUSDT | 15m | 1090 | -88.80 | 90.33 | 35.3 | 0.72 | -0.212 | 44.4 | -4.07 |
| rsi_mean_reversion | BTCUSDT | 15m | 1288 | -94.42 | 94.74 | 34.1 | 0.71 | -0.230 | 54.2 | -4.47 |
| opening_range_breakout | BTCUSDT | 5m | 671 | -93.26 | 93.26 | 28.8 | 0.42 | -0.486 | 21.8 | -7.05 |
| sma_crossover | ETHUSDT | 15m | 1152 | -86.88 | 89.42 | 34.4 | 0.75 | -0.174 | 42.6 | -3.39 |
| rsi_mean_reversion | ETHUSDT | 15m | 1344 | -87.52 | 87.71 | 35.0 | 0.75 | -0.149 | 57.9 | -3.26 |
| opening_range_breakout | ETHUSDT | 5m | 690 | -87.95 | 88.07 | 31.3 | 0.56 | -0.316 | 19.4 | -5.14 |

## Walk-forward, out-of-sample periods only

| Strategy | Symbol | TF | Trades | Return % | Max DD % | Win % | Profit factor | Avg R | Exposure % | Sharpe-like |
|---|---|---|---|---|---|---|---|---|---|---|
| sma_crossover | BTCUSDT | 15m | 787 | -89.15 | 89.85 | 32.4 | 0.60 | -0.310 | 38.4 | -5.52 |
| rsi_mean_reversion | BTCUSDT | 15m | 600 | -60.22 | 62.89 | 33.7 | 0.72 | -0.149 | 83.3 | -2.43 |
| opening_range_breakout | BTCUSDT | 5m | 428 | -80.94 | 81.64 | 28.7 | 0.55 | -0.422 | 37.2 | -5.07 |
| sma_crossover | ETHUSDT | 15m | 753 | -81.51 | 82.42 | 32.0 | 0.65 | -0.224 | 37.8 | -4.16 |
| rsi_mean_reversion | ETHUSDT | 15m | 541 | -42.39 | 51.84 | 34.9 | 0.79 | -0.099 | 68.6 | -1.50 |
| opening_range_breakout | ETHUSDT | 5m | 417 | -71.85 | 73.16 | 28.5 | 0.65 | -0.312 | 38.3 | -3.65 |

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

## sma_crossover - BTC/USDT:USDT 15m

Default parameters: `{'fast': 20, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](sma_crossover-BTCUSDT-15m.png)

- Net result: -8880.03 USDT, of which fees 9280.27 and funding -4.07 were paid
- Signals skipped by the simulator: position-open: 547
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 147

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 1090 | -88.19 | 89.88 | -0.207 |
| 60 | 1090 | -88.80 | 90.33 | -0.212 |
| 300 | 1088 | -89.36 | 90.74 | -0.218 |

### Walk-forward (6 months selection, 2 months test, 9 parameter sets)

> **NO EDGE FOUND: losing both in sample and out of sample.**

Average R in sample: -0.204. Out of sample: -0.310 over 787 trades, return -89.15%, max drawdown 89.85%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-06-01 to 2025-07-31 | `{'fast': 20, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.081 | 92 | -0.113 |
| 2025-08-01 to 2025-09-30 | `{'fast': 20, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.096 | 101 | -0.524 |
| 2025-10-01 to 2025-11-30 | `{'fast': 20, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.265 | 97 | -0.171 |
| 2025-12-01 to 2026-01-31 | `{'fast': 20, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.273 | 91 | -0.282 |
| 2026-02-01 to 2026-03-31 | `{'fast': 10, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.270 | 103 | -0.182 |
| 2026-04-01 to 2026-05-31 | `{'fast': 20, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.208 | 99 | -0.438 |
| 2026-06-01 to 2026-07-31 | `{'fast': 10, 'slow': 100, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.219 | 78 | -0.294 |
| 2026-08-01 to 2026-09-30 | `{'fast': 30, 'slow': 150, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.167 | 52 | -0.419 |
| 2026-10-01 to 2026-11-30 | `{'fast': 20, 'slow': 100, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.231 | 74 | -0.427 |

## rsi_mean_reversion - BTC/USDT:USDT 15m

Default parameters: `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](rsi_mean_reversion-BTCUSDT-15m.png)

- Net result: -9442.33 USDT, of which fees 8016.93 and funding -6.69 were paid
- Signals skipped by the simulator: position-open: 515
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 96

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 1288 | -94.44 | 94.74 | -0.231 |
| 60 | 1288 | -94.42 | 94.74 | -0.230 |
| 300 | 1281 | -94.56 | 94.89 | -0.233 |

### Walk-forward (6 months selection, 2 months test, 9 parameter sets)

> **NO EDGE FOUND: losing both in sample and out of sample.**

Average R in sample: -0.049. Out of sample: -0.149 over 600 trades, return -60.22%, max drawdown 62.89%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-06-01 to 2025-07-31 | `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | 0.029 | 69 | -0.237 |
| 2025-08-01 to 2025-09-30 | `{'period': 7, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.059 | 67 | -0.195 |
| 2025-10-01 to 2025-11-30 | `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.077 | 64 | -0.354 |
| 2025-12-01 to 2026-01-31 | `{'period': 7, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.158 | 63 | 0.016 |
| 2026-02-01 to 2026-03-31 | `{'period': 21, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.081 | 43 | -0.245 |
| 2026-04-01 to 2026-05-31 | `{'period': 7, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.047 | 82 | 0.033 |
| 2026-06-01 to 2026-07-31 | `{'period': 7, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | 0.030 | 80 | -0.184 |
| 2026-08-01 to 2026-09-30 | `{'period': 7, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.016 | 60 | -0.043 |
| 2026-10-01 to 2026-11-30 | `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.064 | 72 | -0.179 |

## opening_range_breakout - BTC/USDT:USDT 5m

Default parameters: `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 30, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}`

![equity](opening_range_breakout-BTCUSDT-5m.png)

- Net result: -9325.54 USDT, of which fees 4610.18 and funding -1.63 were paid
- Signals skipped by the simulator: position-open: 49, price-past-target: 1
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 210

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 672 | -93.21 | 93.21 | -0.485 |
| 60 | 671 | -93.26 | 93.26 | -0.486 |
| 300 | 667 | -92.66 | 92.66 | -0.474 |

### Walk-forward (6 months selection, 2 months test, 6 parameter sets)

> **NO EDGE FOUND: losing both in sample and out of sample.**

Average R in sample: -0.317. Out of sample: -0.422 over 428 trades, return -80.94%, max drawdown 81.64%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-06-01 to 2025-07-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.210 | 45 | -0.179 |
| 2025-08-01 to 2025-09-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.232 | 47 | -0.522 |
| 2025-10-01 to 2025-11-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.349 | 46 | -0.442 |
| 2025-12-01 to 2026-01-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}` | -0.364 | 55 | -0.365 |
| 2026-02-01 to 2026-03-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}` | -0.389 | 30 | -0.173 |
| 2026-04-01 to 2026-05-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.284 | 45 | -0.502 |
| 2026-06-01 to 2026-07-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.212 | 50 | -0.574 |
| 2026-08-01 to 2026-09-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}` | -0.335 | 54 | -0.459 |
| 2026-10-01 to 2026-11-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}` | -0.400 | 56 | -0.470 |

## sma_crossover - ETH/USDT:USDT 15m

Default parameters: `{'fast': 20, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](sma_crossover-ETHUSDT-15m.png)

- Net result: -8687.84 USDT, of which fees 6546.32 and funding 1.79 were paid
- Signals skipped by the simulator: position-open: 454, price-past-target: 1
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 23

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 1153 | -85.98 | 88.51 | -0.168 |
| 60 | 1152 | -86.88 | 89.42 | -0.174 |
| 300 | 1150 | -86.45 | 88.80 | -0.171 |

### Walk-forward (6 months selection, 2 months test, 9 parameter sets)

> **NO EDGE FOUND: losing both in sample and out of sample.**

Average R in sample: -0.068. Out of sample: -0.224 over 753 trades, return -81.51%, max drawdown 82.42%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-06-01 to 2025-07-31 | `{'fast': 20, 'slow': 100, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.082 | 78 | -0.242 |
| 2025-08-01 to 2025-09-30 | `{'fast': 10, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | 0.053 | 106 | -0.202 |
| 2025-10-01 to 2025-11-30 | `{'fast': 10, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.021 | 120 | -0.194 |
| 2025-12-01 to 2026-01-31 | `{'fast': 30, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.085 | 97 | -0.194 |
| 2026-02-01 to 2026-03-31 | `{'fast': 30, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.108 | 102 | -0.266 |
| 2026-04-01 to 2026-05-31 | `{'fast': 30, 'slow': 50, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.169 | 82 | -0.128 |
| 2026-06-01 to 2026-07-31 | `{'fast': 20, 'slow': 100, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.155 | 58 | -0.319 |
| 2026-08-01 to 2026-09-30 | `{'fast': 30, 'slow': 150, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.118 | 62 | -0.325 |
| 2026-10-01 to 2026-11-30 | `{'fast': 20, 'slow': 150, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.152 | 48 | -0.207 |

## rsi_mean_reversion - ETH/USDT:USDT 15m

Default parameters: `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 2.0}`

![equity](rsi_mean_reversion-ETHUSDT-15m.png)

- Net result: -8751.81 USDT, of which fees 5519.85 and funding -43.31 were paid
- Signals skipped by the simulator: position-open: 516
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 8

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 1345 | -87.50 | 87.66 | -0.148 |
| 60 | 1344 | -87.52 | 87.71 | -0.149 |
| 300 | 1342 | -87.40 | 87.63 | -0.149 |

### Walk-forward (6 months selection, 2 months test, 9 parameter sets)

> **NO EDGE FOUND: losing both in sample and out of sample.**

Average R in sample: -0.061. Out of sample: -0.099 over 541 trades, return -42.39%, max drawdown 51.84%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-06-01 to 2025-07-31 | `{'period': 21, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | 0.014 | 36 | -0.326 |
| 2025-08-01 to 2025-09-30 | `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.068 | 67 | -0.230 |
| 2025-10-01 to 2025-11-30 | `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.095 | 34 | -0.055 |
| 2025-12-01 to 2026-01-31 | `{'period': 14, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 1.5}` | -0.171 | 123 | -0.128 |
| 2026-02-01 to 2026-03-31 | `{'period': 21, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 2.0}` | -0.123 | 58 | -0.109 |
| 2026-04-01 to 2026-05-31 | `{'period': 7, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | -0.003 | 77 | -0.066 |
| 2026-06-01 to 2026-07-31 | `{'period': 21, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | 0.016 | 49 | -0.220 |
| 2026-08-01 to 2026-09-30 | `{'period': 7, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | 0.007 | 54 | 0.210 |
| 2026-10-01 to 2026-11-30 | `{'period': 21, 'oversold': 30, 'overbought': 70, 'atr_period': 14, 'atr_stop_multiple': 3.0}` | 0.050 | 43 | 0.051 |

## opening_range_breakout - ETH/USDT:USDT 5m

Default parameters: `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 30, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}`

![equity](opening_range_breakout-ETHUSDT-5m.png)

- Net result: -8795.46 USDT, of which fees 4524.87 and funding 3.76 were paid
- Signals skipped by the simulator: position-open: 25, price-past-stop: 1
- Ideas suppressed by the engine: none
- Breaks in signal history (warm-up restarted): 0
- Trades whose size was reduced by the leverage cap: 89

### Manual execution delay

| Delay (s) | Trades | Return % | Max DD % | Avg R |
|---|---|---|---|---|
| 0 | 691 | -87.84 | 87.94 | -0.314 |
| 60 | 690 | -87.95 | 88.07 | -0.316 |
| 300 | 688 | -87.18 | 87.43 | -0.306 |

### Walk-forward (6 months selection, 2 months test, 6 parameter sets)

> **NO EDGE FOUND: losing both in sample and out of sample.**

Average R in sample: -0.163. Out of sample: -0.312 over 417 trades, return -71.85%, max drawdown 73.16%.

| Test period | Chosen parameters | Train avg R | Test trades | Test avg R |
|---|---|---|---|---|
| 2025-06-01 to 2025-07-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.080 | 47 | -0.402 |
| 2025-08-01 to 2025-09-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.101 | 44 | -0.089 |
| 2025-10-01 to 2025-11-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.200 | 48 | -0.366 |
| 2025-12-01 to 2026-01-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 30, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}` | -0.284 | 58 | -0.171 |
| 2026-02-01 to 2026-03-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}` | -0.148 | 16 | -0.170 |
| 2026-04-01 to 2026-05-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.124 | 43 | -0.170 |
| 2026-06-01 to 2026-07-31 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | 0.009 | 52 | -0.221 |
| 2026-08-01 to 2026-09-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [2.0, 3.0]}` | -0.128 | 52 | -0.693 |
| 2026-10-01 to 2026-11-30 | `{'session_start': '00:00', 'timezone': 'UTC', 'range_minutes': 60, 'trade_window_minutes': 240, 'reward_multiples': [1.0, 2.0]}` | -0.295 | 57 | -0.393 |

## Limitations

- Candle data cannot show the order of prices inside a candle, queue position or order book depth.
- Fees and slippage are assumptions, not a measured account. Funding is valued at the candle open rather than the mark price.
- A human trader may miss signals, hesitate or deviate from them.
- Each run has its own account; combined portfolio risk is not modelled.
- Two symbols over one period are a small sample. Results can differ elsewhere.

## Data files

| File | Rows | SHA-256 |
|---|---|---|
| BTCUSDT-15m.csv | 71136 | `36c94cf099ef5f0fa7dbda2668df98fbf6a9a4f997276bc2e21300f0fc4307b7` |
| BTCUSDT-1m.csv | 1067040 | `8f5a81b09b1e3e41946b3bcd00b9d4f4591ce9147b215b58ee0dde6f74ec0f10` |
| BTCUSDT-5m.csv | 213408 | `4e5a99419d350b8d1f9d09ba4d27c40822f6a3e1ff6d4b447770a76b9731fa80` |
| BTCUSDT-funding.csv | 2223 | `a5b3ccff86faf81e4fab4d7f01ef72ec5dadb6c5a757c195b3d5e3404c83608b` |
| ETHUSDT-15m.csv | 71136 | `5930c2244b863bcb917ee3a7ec5e11a85dc3075221a3fbf3da3fd93c53b26b36` |
| ETHUSDT-1m.csv | 1067040 | `30f7bcc28649c65f4a0978ae69c91223e5412ac845b6117cdd21ad0c90b64e13` |
| ETHUSDT-5m.csv | 213408 | `79ec09cb17310acc58be7e87ed2baf716288321dba24bcb51ff3ac704ed95377` |
| ETHUSDT-funding.csv | 2223 | `133ec7611582991a09ce39186d2f230c688a12e1d6b11c5a2ea8b26325e4958d` |
