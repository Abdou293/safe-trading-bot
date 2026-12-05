"""Polling is tested against a fake exchange with a virtual clock."""

from datetime import timedelta

from conftest import INSTRUMENT, SERIES, START, AlwaysLong, candle, collect
from tradingbot.data.base import TransientDataError
from tradingbot.data.polling import PollingFeed
from tradingbot.data.retry import BackoffPolicy
from tradingbot.domain.events import (
    CandleEvent,
    CandleKind,
    FeedRecovered,
    FeedStale,
    GapDetected,
    GapResolved,
    SourceError,
)
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.engine.outputs import SignalCandidate, SuppressedIdea, SuppressionReason

STEP = SERIES.timeframe.duration


class World:
    """Virtual time plus an exchange that always has the forming candle."""

    def __init__(self, begin=10, local_skew=timedelta(0), page=1000):
        self.now = START + STEP * begin + timedelta(seconds=10)
        self.skew = local_skew
        self.max_page = page
        self.hidden: set[int] = set()
        self.down_until = None
        self.frozen_from = None
        self.sleeps: list[float] = []
        self.jumps: list[timedelta] = []  # extra time passing during the next sleeps

    def clock(self):
        return self.now + self.skew

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)
        if self.jumps:
            self.now += self.jumps.pop(0)

    def _check(self):
        if self.down_until and self.now < self.down_until:
            raise TransientDataError("offline")

    async def server_time(self):
        self._check()
        return self.now

    async def fetch_candles(self, series, since, limit):
        self._check()
        newest = (self.now - START) // STEP  # still forming
        if self.frozen_from is not None:
            newest = min(newest, self.frozen_from - 1)
        first = max(0, -((START - since) // STEP))
        indexes = [i for i in range(first, newest + 1) if i not in self.hidden]
        return [candle(i, 100 + i) for i in indexes[:limit]]

    async def instrument(self, symbol):
        return INSTRUMENT

    async def close(self):
        pass


def run(world, cycles, bars=4):
    feed = PollingFeed(
        world,
        {SERIES: bars},
        clock=world.clock,
        sleep=world.sleep,
        backoff=BackoffPolicy(attempts=2, max_seconds=5),
        max_cycles=cycles,
    )
    return collect(feed.stream([SERIES]))


def index_of(event):
    return (event.candle.open_time - START) // STEP


def candles(events, *kinds):
    return [index_of(e) for e in events if isinstance(e, CandleEvent) and e.kind in kinds]


def of_type(events, kind):
    return [e for e in events if isinstance(e, kind)]


def test_history_then_only_closed_candles():
    world = World()
    events = run(world, cycles=3)
    assert candles(events, CandleKind.HISTORY) == [6, 7, 8, 9]  # 10 is still forming
    assert candles(events, CandleKind.LIVE) == [10, 11, 12]
    for item in of_type(events, CandleEvent):
        assert item.received_at >= item.candle.close_time + timedelta(seconds=3)
    assert world.sleeps[0] == 293  # until 3 seconds after the close


def test_closing_is_judged_by_the_exchange_clock_not_the_local_one():
    events = run(World(local_skew=timedelta(hours=2)), cycles=2)
    assert candles(events, CandleKind.LIVE) == [10, 11]
    assert all(
        e.received_at - e.candle.close_time < timedelta(minutes=1)
        for e in of_type(events, CandleEvent)
        if e.kind is CandleKind.LIVE
    )


def test_history_is_paged():
    assert candles(run(World(page=3), cycles=0, bars=8), CandleKind.HISTORY) == list(range(2, 10))


def test_missed_polls_are_reported_and_backfilled():
    world = World()
    world.jumps = [STEP * 3]
    events = run(world, cycles=1)
    assert candles(events, CandleKind.BACKFILL) == [10, 11, 12]
    assert candles(events, CandleKind.LIVE) == [13]
    [detected] = of_type(events, GapDetected)
    [resolved] = of_type(events, GapResolved)
    assert (detected.missing_from, detected.missing_to) == (START + STEP * 10, START + STEP * 12)
    assert resolved.filled


def test_unfillable_gap_is_reported_and_forces_a_new_warm_up():
    world = World()
    world.hidden = {10}
    world.jumps = [STEP]
    events = run(world, cycles=3)
    assert [r.filled for r in of_type(events, GapResolved)] == [False]
    engine = Engine([StrategyBinding(AlwaysLong(), INSTRUMENT, SERIES)])
    outputs = [o for e in events for o in engine.process(e)]
    reasons = [o.reason for o in outputs if isinstance(o, SuppressedIdea)]
    assert reasons and set(reasons) == {SuppressionReason.GAP}


def test_temporarily_missing_candle_is_recovered():
    world = World()
    world.hidden = {10}
    world.jumps = [STEP]
    original = world.sleep

    async def sleep(seconds):
        await original(seconds)
        if len(world.sleeps) == 2:  # first backfill retry
            world.hidden = set()

    world.sleep = sleep
    events = run(world, cycles=1)
    assert [r.filled for r in of_type(events, GapResolved)] == [True]
    assert candles(events, CandleKind.BACKFILL) == [10]


def test_stale_feed_is_reported_once_and_recovers():
    world = World()
    world.frozen_from = 10
    world.jumps = [STEP * 2]
    original = world.sleep

    async def sleep(seconds):
        await original(seconds)
        if len(world.sleeps) == 5:
            world.frozen_from = None

    world.sleep = sleep
    events = run(world, cycles=8)
    assert len(of_type(events, FeedStale)) == 1
    assert len(of_type(events, FeedRecovered)) == 1
    assert candles(events, CandleKind.LIVE)


def test_outage_is_reported_then_late_candles_cannot_signal():
    world = World()
    original = world.sleep

    async def sleep(seconds):
        await original(seconds)
        if len(world.sleeps) == 1:
            world.down_until = world.now + STEP * 4

    world.sleep = sleep
    events = run(world, cycles=40)
    assert len(of_type(events, SourceError)) == 1
    assert of_type(events, FeedRecovered)
    assert of_type(events, GapDetected)
    engine = Engine([StrategyBinding(AlwaysLong(), INSTRUMENT, SERIES)])
    outputs = [o for e in events for o in engine.process(e)]
    late = [o for o in outputs if isinstance(o, SuppressedIdea)]
    assert {o.reason for o in late} == {SuppressionReason.LATE}
    assert any(isinstance(o, SignalCandidate) for o in outputs)


def test_outage_at_start_up_is_survived():
    world = World()
    world.down_until = world.now + timedelta(seconds=30)
    events = run(world, cycles=0)
    assert isinstance(events[0], SourceError)
    assert isinstance(events[1], FeedRecovered)
    assert candles(events, CandleKind.HISTORY)


def test_replaying_recorded_events_gives_identical_outputs():
    world = World()
    world.jumps = [timedelta(0), STEP * 2]
    events = run(world, cycles=8)

    def outputs():
        engine = Engine([StrategyBinding(AlwaysLong(), INSTRUMENT, SERIES)])
        return [o for e in events for o in engine.process(e)]

    assert outputs() == outputs()


def test_overdue_candle_is_not_polled_aggressively():
    world = World()
    world.frozen_from = 10
    run(world, cycles=40)
    assert world.sleeps[1] == 2
    assert world.sleeps[-1] == 30
