"""What the engine emits. Sinks decide what to do with it."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.ideas import TradeIdea


class SuppressionReason(StrEnum):
    LATE = "late"
    WARM_UP = "warm-up"
    GAP = "gap"


class AlertKind(StrEnum):
    GAP_DETECTED = "gap-detected"
    GAP_RESOLVED = "gap-resolved"
    SERIES_RESET = "series-reset"  # history is broken: warming up again
    SERIES_RECOVERED = "series-recovered"  # warm-up after a reset is complete
    FEED_STALE = "feed-stale"
    FEED_RECOVERED = "feed-recovered"
    SOURCE_ERROR = "source-error"
    CANDLE_CONFLICT = "candle-conflict"
    OUT_OF_ORDER = "out-of-order"
    STRATEGY_ERROR = "strategy-error"
    FUNDING_CONFLICT = "funding-conflict"


@dataclass(frozen=True, slots=True)
class SignalCandidate:
    """A fresh, valid idea. Sizing, risk rules and the signal ID are applied later."""

    strategy: str
    series: SeriesKey
    candle_close_time: datetime
    idea: TradeIdea


@dataclass(frozen=True, slots=True)
class SuppressedIdea:
    """An idea that must not be sent as a signal, kept so it can be journalled."""

    strategy: str
    series: SeriesKey
    candle_close_time: datetime
    idea: TradeIdea
    reason: SuppressionReason


@dataclass(frozen=True, slots=True)
class HealthAlert:
    kind: AlertKind
    series: SeriesKey
    at: datetime
    message: str


EngineOutput = SignalCandidate | SuppressedIdea | HealthAlert
