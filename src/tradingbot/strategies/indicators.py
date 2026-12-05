"""Standard indicators on float arrays. Positions without enough data are NaN."""

import numpy as np


def sma(values: np.ndarray, period: int) -> np.ndarray:
    result = np.full(len(values), np.nan)
    if len(values) >= period:
        windows = np.lib.stride_tricks.sliding_window_view(values, period)
        result[period - 1 :] = windows.mean(axis=1)
    return result


def _smooth(values: np.ndarray, period: int, alpha: float) -> np.ndarray:
    """Recursive average seeded with the simple mean of the first ``period`` values."""
    result = np.full(len(values), np.nan)
    if len(values) < period:
        return result
    current = float(values[:period].mean())
    result[period - 1] = current
    for index in range(period, len(values)):
        current += alpha * (float(values[index]) - current)
        result[index] = current
    return result


def ema(values: np.ndarray, period: int) -> np.ndarray:
    return _smooth(values, period, 2.0 / (period + 1))


def rsi(closes: np.ndarray, period: int) -> np.ndarray:
    """Relative Strength Index with Wilder smoothing."""
    result = np.full(len(closes), np.nan)
    if len(closes) <= period:
        return result
    changes = np.diff(closes)
    gains = _smooth(np.maximum(changes, 0.0), period, 1.0 / period)[period - 1 :]
    losses = _smooth(np.maximum(-changes, 0.0), period, 1.0 / period)[period - 1 :]
    total = gains + losses
    values = np.divide(100.0 * gains, total, out=np.full(len(total), 50.0), where=total > 0)
    result[period:] = values
    return result


def atr(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int) -> np.ndarray:
    """Average True Range with Wilder smoothing."""
    result = np.full(len(closes), np.nan)
    if len(closes) <= period:
        return result
    previous = closes[:-1]
    true_range = np.maximum.reduce(
        [highs[1:] - lows[1:], np.abs(highs[1:] - previous), np.abs(lows[1:] - previous)]
    )
    result[1:] = _smooth(true_range, period, 1.0 / period)
    return result
