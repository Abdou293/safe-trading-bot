"""Follows a signal on fine-grained candles, with the backtester's fill rules.

This describes what the market did, not what the user's account did.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from tradingbot.domain.candle import Candle
from tradingbot.domain.fills import entry_block, stop_reached, target_reached
from tradingbot.signals.models import Signal, SignalStatus


class FollowUpKind(StrEnum):
    TARGET = "target"
    STOP = "stop"
    EXPIRED = "expired"


@dataclass(frozen=True)
class FollowUp:
    kind: FollowUpKind
    at: datetime
    price: Decimal | None = None
    number: int = 0  # which target, starting at 1
    final: bool = True
    reason: str = ""


def advance(signal: Signal, candle: Candle, latency: timedelta) -> tuple[Signal, list[FollowUp]]:
    """Apply one candle. Candles already applied, or from another symbol, change nothing."""
    if (
        not signal.active
        or candle.series.symbol != signal.series.symbol
        or candle.open_time < signal.checked_until
    ):
        return signal, []
    if signal.status is SignalStatus.PENDING:
        if candle.open_time < signal.candle_close_time + latency:
            return signal, []  # too early to have been entered
        if candle.open_time >= signal.valid_until:
            return _expire(signal, candle, "no-data")
        blocked = entry_block(candle.open, signal.direction, signal.stop, signal.targets[0])
        if blocked:
            return _expire(signal, candle, blocked)
        signal = replace(signal, status=SignalStatus.OPEN)
    return _watch_exits(signal, candle)


def _expire(signal: Signal, candle: Candle, reason: str) -> tuple[Signal, list[FollowUp]]:
    at = candle.close_time
    expired = replace(
        signal, status=SignalStatus.EXPIRED, outcome=reason, closed_at=at, checked_until=at
    )
    return expired, [FollowUp(FollowUpKind.EXPIRED, at, reason=reason)]


def _watch_exits(signal: Signal, candle: Candle) -> tuple[Signal, list[FollowUp]]:
    at = candle.close_time
    signal = replace(signal, checked_until=at)
    if stop_reached(candle, signal.direction, signal.stop):  # the stop wins in the same candle
        closed = replace(signal, status=SignalStatus.CLOSED, outcome="stop", closed_at=at)
        return closed, [FollowUp(FollowUpKind.STOP, at, signal.stop)]
    follow_ups = []
    while signal.targets_hit < len(signal.targets):
        target = signal.targets[signal.targets_hit]
        if not target_reached(candle, signal.direction, target, signal.tick_size):
            break
        signal = replace(signal, targets_hit=signal.targets_hit + 1)
        final = signal.targets_hit == len(signal.targets)
        follow_ups.append(FollowUp(FollowUpKind.TARGET, at, target, signal.targets_hit, final))
    if signal.targets_hit == len(signal.targets):
        signal = replace(signal, status=SignalStatus.CLOSED, outcome="targets", closed_at=at)
    return signal, follow_ups
