"""Backtest / live parity.

A live session runs through ``PollingFeed`` against a fake exchange with delays, a hole and
missed polls. Everything it saw is recorded, then replayed through the backtester.
"""

from collections import Counter
from datetime import timedelta

from conftest import INSTRUMENT, SERIES, START, collect
from tradingbot.backtest.dataset import write_candles
from tradingbot.backtest.signals import candidates, generate_outputs
from tradingbot.data.base import TransientDataError
from tradingbot.data.csv_adapter import CsvAdapter
from tradingbot.data.polling import PollingFeed
from tradingbot.data.recording import RecordingAdapter, ReplayAdapter, decode, encode
from tradingbot.data.retry import BackoffPolicy
from tradingbot.data.simulated import generate_candles
from tradingbot.domain.events import (
    CandleEvent,
    FeedRecovered,
    FeedStale,
    GapDetected,
    GapResolved,
    SourceError,
)
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.engine.outputs import HealthAlert, SuppressedIdea, SuppressionReason
from tradingbot.strategies.registry import create_strategy

STEP = SERIES.timeframe.duration
CANDLES = generate_candles(SERIES, INSTRUMENT, START, 900, seed=11)
LIVE_FROM = 200


class Exchange:
    max_page = 1000

    def __init__(self, hidden=(), outage=None, jumps=None):
        self.now = START + STEP * LIVE_FROM + timedelta(seconds=10)
        self.hidden = set(hidden)
        self.outage = outage or (None, None)
        self.jumps = jumps or {}
        self.sleeps = 0

    async def sleep(self, seconds):
        self.sleeps += 1
        self.now += timedelta(seconds=seconds) + self.jumps.get(self.sleeps, timedelta(0))

    def _check(self):
        begin, finish = self.outage
        if begin and START + STEP * begin <= self.now < START + STEP * finish:
            raise TransientDataError("offline")

    async def server_time(self):
        self._check()
        return self.now

    async def fetch_candles(self, series, since, limit):
        self._check()
        newest = (self.now - START) // STEP
        return [
            c
            for i, c in enumerate(CANDLES[: newest + 1])
            if c.open_time >= since and i not in self.hidden
        ][:limit]


def make_engine():
    strategies = [
        create_strategy("sma_crossover", {"fast": 3, "slow": 8, "atr_period": 5}),
        create_strategy("rsi_mean_reversion", {"period": 4, "atr_period": 4}),
    ]
    return Engine([StrategyBinding(s, INSTRUMENT, SERIES) for s in strategies])


def live_session(exchange, path, cycles):
    engine = make_engine()
    feed = PollingFeed(
        exchange,
        engine.required_history(),
        clock=lambda: exchange.now,
        sleep=exchange.sleep,
        backoff=BackoffPolicy(attempts=2, max_seconds=5),
        max_cycles=cycles,
    )
    return generate_outputs(RecordingAdapter(feed, path), engine)


def test_replayed_live_session_gives_identical_signals(tmp_path):
    exchange = Exchange(hidden={420}, outage=(300, 306), jumps={60: STEP * 4, 150: STEP * 3})
    recording = tmp_path / "session.jsonl"
    live = live_session(exchange, recording, cycles=600)
    replayed = generate_outputs(ReplayAdapter(recording), make_engine())

    assert replayed == live
    assert candidates(replayed) == candidates(live)
    # The session really exercised the difficult paths.
    assert len(candidates(live)) > 10
    reasons = Counter(o.reason for o in live if isinstance(o, SuppressedIdea))
    assert reasons[SuppressionReason.LATE] > 0
    assert reasons[SuppressionReason.GAP] > 0
    assert any(isinstance(o, HealthAlert) for o in live)


def test_clean_live_session_matches_a_plain_historical_backtest(tmp_path):
    live = candidates(live_session(Exchange(), tmp_path / "s.jsonl", cycles=500))
    csv_path = tmp_path / "history.csv"
    write_candles(csv_path, CANDLES)
    historical = candidates(generate_outputs(CsvAdapter({SERIES: csv_path}), make_engine()))

    first, last = START + STEP * LIVE_FROM, max(s.candle_close_time for s in live)
    assert len(live) > 10
    assert live == [s for s in historical if first < s.candle_close_time <= last]


def test_every_event_type_survives_recording():
    events = [
        CandleEvent(CANDLES[0], CANDLES[0].close_time),
        GapDetected(SERIES, START, START + STEP, START),
        GapResolved(SERIES, START, False),
        FeedStale(SERIES, START, START),
        FeedRecovered(SERIES, START),
        SourceError(SERIES, START, "offline"),
    ]
    assert [decode(encode(e)) for e in events] == events


def test_replay_only_returns_requested_series(tmp_path):
    path = tmp_path / "s.jsonl"
    path.write_text(encode(FeedRecovered(SERIES, START)) + "\n")
    assert len(collect(ReplayAdapter(path).stream([SERIES]))) == 1
    assert collect(ReplayAdapter(path).stream([])) == []
