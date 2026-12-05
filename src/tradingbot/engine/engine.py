"""The single event-driven engine used by backtest, paper and live-signal modes.

It is synchronous and deterministic: the same events in the same order always produce the
same outputs. It performs no I/O and never reads the system clock.
"""

from bisect import bisect_left
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.events import (
    CandleEvent,
    CandleKind,
    FeedRecovered,
    FeedStale,
    FundingEvent,
    FundingRate,
    GapDetected,
    GapResolved,
    MarketEvent,
    SourceError,
)
from tradingbot.domain.instrument import Instrument
from tradingbot.engine.outputs import (
    AlertKind,
    EngineOutput,
    HealthAlert,
    SignalCandidate,
    SuppressedIdea,
    SuppressionReason,
)
from tradingbot.strategies.base import CandleWindow, Strategy

FUNDING_KEPT = 64  # settlements remembered per symbol


@dataclass(frozen=True)
class StrategyBinding:
    """A strategy instance attached to one series."""

    strategy: Strategy
    instrument: Instrument
    series: SeriesKey


class _SeriesState:
    def __init__(self, bindings: list[StrategyBinding]) -> None:
        self.bindings = bindings
        self.capacity = max(b.strategy.window_bars(b.series.timeframe) for b in bindings)
        self.candles: deque[Candle] = deque(maxlen=self.capacity)
        self.warmup_reason = SuppressionReason.WARM_UP
        self.recovering = False


class Engine:
    def __init__(
        self,
        bindings: Iterable[StrategyBinding],
        max_signal_delay: timedelta = timedelta(seconds=60),
    ) -> None:
        grouped: dict[SeriesKey, list[StrategyBinding]] = {}
        for binding in bindings:
            if binding.instrument.symbol != binding.series.symbol:
                raise ValueError(f"instrument does not match series {binding.series}")
            group = grouped.setdefault(binding.series, [])
            if any(b.strategy.name == binding.strategy.name for b in group):
                raise ValueError(f"{binding.strategy.name} is bound twice to {binding.series}")
            group.append(binding)
        if not grouped:
            raise ValueError("the engine needs at least one strategy")
        self._max_signal_delay = max_signal_delay
        self._series = {key: _SeriesState(group) for key, group in sorted(grouped.items())}
        self.duplicates_ignored = 0
        self._funding: dict[str, list[FundingRate]] = {
            key.symbol: []
            for key, group in grouped.items()
            if any(b.strategy.uses_funding for b in group)
        }

    def required_history(self) -> dict[SeriesKey, int]:
        """Candles a data source should preload for each series."""
        return {key: state.capacity for key, state in self._series.items()}

    def required_funding(self) -> set[str]:
        """Symbols whose funding settlements a data source should deliver."""
        return set(self._funding)

    def process(self, event: MarketEvent) -> list[EngineOutput]:
        match event:
            case CandleEvent():
                return self._on_candle(event)
            case FundingEvent():
                return self._on_funding(event)
            case GapDetected(series=series, missing_from=first, missing_to=last, at=at):
                message = f"missing candles from {first.isoformat()} to {last.isoformat()}"
                return [HealthAlert(AlertKind.GAP_DETECTED, series, at, message)]
            case GapResolved(series=series, at=at, filled=filled):
                message = "gap backfilled" if filled else "gap could not be fully backfilled"
                return [HealthAlert(AlertKind.GAP_RESOLVED, series, at, message)]
            case FeedStale(series=series, at=at, expected_open=expected):
                message = f"no data for the candle opening {expected.isoformat()}"
                return [HealthAlert(AlertKind.FEED_STALE, series, at, message)]
            case FeedRecovered(series=series, at=at):
                return [HealthAlert(AlertKind.FEED_RECOVERED, series, at, "data is flowing again")]
            case SourceError(series=series, at=at, message=message):
                return [HealthAlert(AlertKind.SOURCE_ERROR, series, at, message)]
            case _:
                raise TypeError(f"unknown event: {event!r}")

    def _on_funding(self, event: FundingEvent) -> list[EngineOutput]:
        known = self._funding.get(event.symbol)
        if known is None:
            return []  # no strategy on this symbol uses funding
        index = bisect_left(known, event.settled_at, key=lambda f: f.settled_at)
        if index < len(known) and known[index].settled_at == event.settled_at:
            if known[index].rate == event.rate:
                self.duplicates_ignored += 1
                return []
            series = next(key for key in self._series if key.symbol == event.symbol)
            message = f"funding at {event.settled_at.isoformat()} changed; keeping the first"
            return [HealthAlert(AlertKind.FUNDING_CONFLICT, series, event.received_at, message)]
        known.insert(index, FundingRate(event.settled_at, event.rate))
        del known[:-FUNDING_KEPT]
        return []

    def _funding_before(self, symbol: str, moment: datetime) -> FundingRate | None:
        known = self._funding.get(symbol, [])
        index = bisect_left(known, moment, key=lambda f: f.settled_at)
        return known[index - 1] if index else None

    def _on_candle(self, event: CandleEvent) -> list[EngineOutput]:
        candle, series = event.candle, event.series
        state = self._series.get(series)
        if state is None:
            raise ValueError(f"no strategy is bound to {series}")

        outputs: list[EngineOutput] = []
        if state.candles:
            last = state.candles[-1]
            if candle.open_time <= last.open_time:
                return self._on_old_candle(state, event)
            if candle.open_time != last.close_time:
                state.candles.clear()
                state.warmup_reason = SuppressionReason.GAP
                state.recovering = True
                message = (
                    f"history broken between {last.close_time.isoformat()} and "
                    f"{candle.open_time.isoformat()}; warming up again"
                )
                outputs.append(
                    HealthAlert(AlertKind.SERIES_RESET, series, event.received_at, message)
                )

        state.candles.append(candle)
        if state.recovering and len(state.candles) == state.capacity:
            state.recovering = False
            outputs.append(
                HealthAlert(
                    AlertKind.SERIES_RECOVERED, series, event.received_at, "warm-up complete"
                )
            )
        if event.kind is not CandleKind.HISTORY:
            outputs.extend(self._evaluate(state, event))
        return outputs

    def _on_old_candle(self, state: _SeriesState, event: CandleEvent) -> list[EngineOutput]:
        candle = event.candle
        for known in reversed(state.candles):
            if known.open_time == candle.open_time:
                if known == candle:
                    self.duplicates_ignored += 1
                    return []
                kind, text = AlertKind.CANDLE_CONFLICT, "differs from the candle already processed"
                break
        else:
            kind, text = AlertKind.OUT_OF_ORDER, "arrived out of order"
        message = f"candle {candle.open_time.isoformat()} {text}; ignored"
        return [HealthAlert(kind, event.series, event.received_at, message)]

    def _evaluate(self, state: _SeriesState, event: CandleEvent) -> list[EngineOutput]:
        series = event.series
        candles = tuple(state.candles)
        close_time = event.candle.close_time
        outputs: list[EngineOutput] = []
        for binding in state.bindings:
            strategy = binding.strategy
            needed = strategy.window_bars(series.timeframe)
            if len(candles) < strategy.min_bars(series.timeframe):
                continue
            try:
                funding = (
                    self._funding_before(series.symbol, close_time)
                    if strategy.uses_funding
                    else None
                )
                window = CandleWindow(series, candles[-needed:], funding)
                idea = strategy.on_candle(window, binding.instrument)
            except Exception as error:  # one faulty strategy must not stop the others
                message = f"{strategy.name} failed: {type(error).__name__}: {error}"
                outputs.append(
                    HealthAlert(AlertKind.STRATEGY_ERROR, series, event.received_at, message)
                )
                continue
            if idea is None:
                continue
            reason = None
            if len(candles) < needed:
                reason = state.warmup_reason
            elif self._is_late(event, close_time):
                reason = SuppressionReason.LATE
            if reason is None:
                outputs.append(SignalCandidate(strategy.name, series, close_time, idea))
            else:
                outputs.append(SuppressedIdea(strategy.name, series, close_time, idea, reason))
        return outputs

    def _is_late(self, event: CandleEvent, close_time: datetime) -> bool:
        if event.kind is CandleKind.BACKFILL:
            return True
        return event.received_at - close_time > self._max_signal_delay
