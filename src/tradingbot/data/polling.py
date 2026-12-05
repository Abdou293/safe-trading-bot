"""Turns any ``CandleFetcher`` into a live ``DataAdapter`` by polling.

Only candles that are closed according to the source's own clock are released. Missed
candles are reported as a gap, backfilled and marked so they cannot become fresh signals.
The wall clock is read here, at the edge, and written into the events.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tradingbot.data.base import CandleFetcher, TransientDataError
from tradingbot.data.ordering import chronological
from tradingbot.data.retry import BackoffPolicy, Sleep, call_with_backoff
from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.events import (
    CandleEvent,
    CandleKind,
    FeedRecovered,
    FeedStale,
    FundingEvent,
    GapDetected,
    GapResolved,
    MarketEvent,
    SourceError,
)

# Funding preloaded at start-up; strategies ignore anything much older than a day.
FUNDING_HISTORY = timedelta(days=7)


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class _Cursor:
    next_open: datetime
    unhealthy: bool = False
    stale_reported: bool = False
    error_reported: bool = False


class PollingFeed:
    def __init__(
        self,
        fetcher: CandleFetcher,
        history_bars: Mapping[SeriesKey, int],
        *,
        funding_symbols: Collection[str] = (),
        resume_from: Mapping[SeriesKey, datetime] | None = None,
        settle: timedelta = timedelta(seconds=3),
        retry_interval: timedelta = timedelta(seconds=2),
        unhealthy_interval: timedelta = timedelta(seconds=30),
        stale_after_bars: int = 2,
        backfill_attempts: int = 3,
        backoff: BackoffPolicy | None = None,
        clock: Callable[[], datetime] = utc_now,
        sleep: Sleep = asyncio.sleep,
        max_cycles: int | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._history_bars = dict(history_bars)
        if funding_symbols and not hasattr(fetcher, "fetch_funding_rates"):
            raise ValueError("this data source cannot provide funding rates")
        self._funding_symbols = sorted(funding_symbols)
        self._funding_since: dict[str, datetime] = {}
        # Close time of the last candle a previous run processed, per series.
        self._resume_from = dict(resume_from or {})
        self._funding_failed: set[str] = set()
        self._settle = settle
        self._retry_interval = retry_interval
        self._unhealthy_interval = unhealthy_interval
        self._stale_after_bars = stale_after_bars
        self._backfill_attempts = backfill_attempts
        self._backoff = backoff or BackoffPolicy()
        self._clock = clock
        self._sleep = sleep
        self._max_cycles = max_cycles
        self._offset = timedelta(0)  # source clock minus local clock

    async def stream(self, series: Sequence[SeriesKey]) -> AsyncIterator[MarketEvent]:
        cursors: dict[SeriesKey, _Cursor] = {}
        history: list[Candle] = []
        missed: dict[SeriesKey, list[Candle]] = {}
        funding: list[FundingEvent] = []
        error_reported = False
        while True:  # an outage at start-up must not kill the process
            try:
                await self._sync_clock()
                for key in sorted(series):
                    if key in cursors:
                        continue
                    candles = await self._load_history(key)
                    resume = self._resume_from.get(key)
                    new = [c for c in candles if resume is not None and c.close_time > resume]
                    history.extend(candles[: len(candles) - len(new)])
                    if new:
                        missed[key] = new
                    floor = key.timeframe.floor(self._now())
                    cursors[key] = _Cursor(candles[-1].close_time if candles else floor)
                for symbol in self._funding_symbols:
                    funding.extend(await self._fetch_funding(symbol))
                break
            except TransientDataError as error:
                if not error_reported:
                    error_reported = True
                    for key in sorted(series):
                        yield SourceError(key, self._now(), f"{type(error).__name__}: {error}")
                await self._sleep(self._backoff.max_seconds)
        if error_reported:
            for key in sorted(series):
                yield FeedRecovered(key, self._now())
        for settled in funding:
            yield settled
        received_at = self._now()
        for candle in chronological(history):
            yield CandleEvent(candle, received_at, CandleKind.HISTORY)
        for event in self._resume_events(missed, received_at):
            yield event

        cycles = 0
        while self._max_cycles is None or cycles < self._max_cycles:
            await self._sleep(self._seconds_until_due(cursors))
            # On failure keep the last known offset; fetching below reports the outage.
            with contextlib.suppress(TransientDataError):
                await self._sync_clock()
            # Funding first, so it is known when the candles after it are evaluated.
            async for event in self._poll_funding(cursors):
                yield event
            # Shorter timeframes first, matching the order of recorded and historical data.
            for key, cursor in sorted(cursors.items(), key=lambda i: _poll_order(i[0])):
                async for event in self._poll(key, cursor):
                    yield event
            cycles += 1

    def _now(self) -> datetime:
        return self._clock() + self._offset

    async def _sync_clock(self) -> None:
        server = await call_with_backoff(self._fetcher.server_time, self._backoff, self._sleep)
        self._offset = server - self._clock()

    def _seconds_until_due(self, cursors: Mapping[SeriesKey, _Cursor]) -> float:
        now = self._now()
        waits = []
        for key, cursor in cursors.items():
            due = cursor.next_open + key.timeframe.duration + self._settle
            # Poll less aggressively once a series is unhealthy or long overdue.
            slow = cursor.unhealthy or now - due > self._unhealthy_interval
            floor = self._unhealthy_interval if slow else self._retry_interval
            waits.append(max(due - now, floor))
        return min(waits).total_seconds()

    async def _fetch_funding(self, symbol: str) -> list[FundingEvent]:
        """Settlements not delivered yet."""
        resumed = [moment for key, moment in self._resume_from.items() if key.symbol == symbol]
        start = min([self._now(), *resumed]) - FUNDING_HISTORY
        since = self._funding_since.get(symbol, start)
        rows = await call_with_backoff(
            lambda: self._fetcher.fetch_funding_rates(symbol, since), self._backoff, self._sleep
        )
        now = self._now()
        new = [(moment, rate) for moment, rate in rows if since <= moment <= now]
        if new:
            self._funding_since[symbol] = new[-1][0] + timedelta(milliseconds=1)
        return [FundingEvent(symbol, moment, rate, now) for moment, rate in new]

    async def _poll_funding(
        self, cursors: Mapping[SeriesKey, _Cursor]
    ) -> AsyncIterator[MarketEvent]:
        for symbol in self._funding_symbols:
            due = [
                key
                for key, cursor in cursors.items()
                if key.symbol == symbol
                and self._now() >= cursor.next_open + key.timeframe.duration + self._settle
            ]
            if not due:
                continue
            try:
                events = await self._fetch_funding(symbol)
            except TransientDataError as error:
                if symbol not in self._funding_failed:
                    self._funding_failed.add(symbol)
                    message = f"funding rates: {type(error).__name__}: {error}"
                    yield SourceError(due[0], self._now(), message)
                continue
            self._funding_failed.discard(symbol)
            for event in events:
                yield event

    def _resume_events(
        self, missed: Mapping[SeriesKey, list[Candle]], received_at: datetime
    ) -> list[MarketEvent]:
        """Candles that closed while the process was down. Only the newest may be live."""
        events: list[MarketEvent] = []
        gaps = {key: candles for key, candles in missed.items() if len(candles) > 1}
        for key, candles in sorted(gaps.items()):
            events.append(
                GapDetected(key, self._resume_from[key], candles[-2].open_time, received_at)
            )
        newest = {(key, candles[-1].open_time) for key, candles in missed.items()}
        for candle in chronological(c for candles in missed.values() for c in candles):
            live = (candle.series, candle.open_time) in newest
            kind = CandleKind.LIVE if live else CandleKind.BACKFILL
            events.append(CandleEvent(candle, received_at, kind))
        for key, candles in sorted(gaps.items()):
            filled = _is_contiguous(self._resume_from[key], candles)
            events.append(GapResolved(key, received_at, filled=filled))
        return events

    async def _load_history(self, key: SeriesKey) -> list[Candle]:
        """The warm-up window, plus everything after the resume point."""
        bars = self._history_bars[key]
        floor = key.timeframe.floor(self._now())
        resume = self._resume_from.get(key)
        start = floor if resume is None else min(resume, floor)
        candles = await self._fetch_closed(key, start - key.timeframe.duration * (bars + 1))
        if resume is None:
            return candles[-bars:]
        older = [c for c in candles if c.close_time <= resume]
        return older[-bars:] + candles[len(older) :]

    async def _fetch_closed(self, key: SeriesKey, since: datetime) -> list[Candle]:
        """All closed candles opening at or after ``since``, paging as needed."""
        found: dict[datetime, Candle] = {}
        cursor = since
        while cursor + key.timeframe.duration + self._settle <= self._now():
            start = cursor
            batch = await call_with_backoff(
                lambda since=start: self._fetcher.fetch_candles(key, since, self._fetcher.max_page),
                self._backoff,
                self._sleep,
            )
            now = self._now()
            closed = [
                c for c in batch if c.open_time >= start and c.close_time + self._settle <= now
            ]
            if not closed:
                break
            found.update((c.open_time, c) for c in closed)
            cursor = max(c.close_time for c in closed)
        return [found[open_time] for open_time in sorted(found)]

    async def _poll(self, key: SeriesKey, cursor: _Cursor) -> AsyncIterator[MarketEvent]:
        duration = key.timeframe.duration
        expected = cursor.next_open
        if self._now() < expected + duration + self._settle:
            return
        try:
            candles = await self._fetch_closed(key, expected)
        except TransientDataError as error:
            cursor.unhealthy = True
            if not cursor.error_reported:
                cursor.error_reported = True
                yield SourceError(key, self._now(), f"{type(error).__name__}: {error}")
            candles = []
        if not candles:
            overdue = self._now() - (expected + duration)
            if overdue >= duration * self._stale_after_bars and not cursor.stale_reported:
                cursor.unhealthy = cursor.stale_reported = True
                yield FeedStale(key, self._now(), expected)
            return

        if cursor.unhealthy:
            cursor.unhealthy = cursor.stale_reported = cursor.error_reported = False
            yield FeedRecovered(key, self._now())

        newest_open = candles[-1].open_time
        missed = len(candles) > 1 or candles[0].open_time != expected
        if missed:
            yield GapDetected(key, expected, newest_open - duration, self._now())
            candles = await self._backfill(key, expected, candles)

        received_at = self._now()
        for candle in candles:
            kind = CandleKind.LIVE if candle is candles[-1] else CandleKind.BACKFILL
            yield CandleEvent(candle, received_at, kind)
        if missed:
            yield GapResolved(key, received_at, filled=_is_contiguous(expected, candles))
        cursor.next_open = candles[-1].close_time

    async def _backfill(
        self, key: SeriesKey, expected: datetime, candles: list[Candle]
    ) -> list[Candle]:
        found = {c.open_time: c for c in candles}
        for attempt in range(self._backfill_attempts):
            ordered = [found[open_time] for open_time in sorted(found)]
            if _is_contiguous(expected, ordered):
                return ordered
            await self._sleep(self._backoff.delay(attempt, TransientDataError()))
            try:
                found.update((c.open_time, c) for c in await self._fetch_closed(key, expected))
            except TransientDataError:
                continue
        return [found[open_time] for open_time in sorted(found)]


def _poll_order(key: SeriesKey) -> tuple[timedelta, str]:
    return key.timeframe.duration, key.symbol


def _is_contiguous(expected: datetime, candles: list[Candle]) -> bool:
    for candle in candles:
        if candle.open_time != expected:
            return False
        expected = candle.close_time
    return True
