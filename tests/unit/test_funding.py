"""Funding settlements flow through the same engine in live, replay and backtest."""

from datetime import timedelta
from decimal import Decimal

import pytest
from test_parity import CANDLES, LIVE_FROM, Exchange

from conftest import INSTRUMENT, SERIES, START, collect, event
from tradingbot.backtest.dataset import write_candles, write_funding
from tradingbot.backtest.signals import candidates, generate_outputs
from tradingbot.data.base import TransientDataError
from tradingbot.data.csv_adapter import CsvAdapter
from tradingbot.data.polling import PollingFeed
from tradingbot.data.recording import RecordingAdapter, ReplayAdapter, decode, encode
from tradingbot.data.retry import BackoffPolicy
from tradingbot.domain.events import CandleEvent, FundingEvent, SourceError
from tradingbot.domain.ideas import Direction
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.engine.outputs import AlertKind
from tradingbot.strategies.registry import create_strategy

STEP = SERIES.timeframe.duration
HOUR = timedelta(hours=1)
# One settlement per hour, alternating between crowded longs and crowded shorts.
RATES = [(START + HOUR * i, Decimal("0.001") * (-1) ** i) for i in range(80)]


def make_engine():
    strategy = create_strategy("funding_extreme", {"atr_period": 4})
    return Engine([StrategyBinding(strategy, INSTRUMENT, SERIES)])


def settled(moment, rate="0.001"):
    return FundingEvent(SERIES.symbol, moment, Decimal(rate), moment)


def feed_engine(funding, last_open=99.5, last_close=99, index=30):
    engine = make_engine()
    for item in funding:
        engine.process(item)
    for i in range(index):
        engine.process(event(i, 100))
    return engine.process(event(index, last_close, open_=last_open))


def close_of(index):
    return START + STEP * (index + 1)


def test_crowded_longs_and_a_falling_candle_give_a_short():
    [signal] = feed_engine([settled(close_of(30) - HOUR)])
    assert signal.idea.direction is Direction.SHORT


def test_crowded_shorts_and_a_rising_candle_give_a_long():
    [signal] = feed_engine([settled(close_of(30) - HOUR, "-0.001")], 99, 99.5)
    assert signal.idea.direction is Direction.LONG


@pytest.mark.parametrize(
    "funding",
    [
        [],
        [settled(close_of(30) - HOUR, "0.0001")],  # not extreme
        [settled(close_of(30))],  # settles with the close: not known yet
        [settled(close_of(30) + HOUR)],  # the future
        [settled(close_of(30) - HOUR * 17)],  # too old
    ],
)
def test_no_signal_without_a_usable_extreme(funding):
    assert feed_engine(funding) == []


def test_only_strategies_that_use_funding_ask_for_it():
    assert make_engine().required_funding() == {SERIES.symbol}
    other = Engine([StrategyBinding(create_strategy("sma_crossover"), INSTRUMENT, SERIES)])
    assert other.required_funding() == set()
    assert other.process(settled(START)) == []


def test_repeated_and_changed_payments():
    engine = make_engine()
    assert engine.process(settled(START)) == []
    assert engine.process(settled(START)) == []
    assert engine.duplicates_ignored == 1
    [alert] = engine.process(settled(START, "0.002"))
    assert alert.kind is AlertKind.FUNDING_CONFLICT


def test_funding_survives_recording(tmp_path):
    item = settled(START, "-0.000125")
    assert decode(encode(item)) == item
    path = tmp_path / "s.jsonl"
    path.write_text(encode(item) + "\n")
    assert collect(ReplayAdapter(path).stream([SERIES])) == [item]


class Perpetual(Exchange):
    funding_down = (None, None)

    async def fetch_funding_rates(self, symbol, since):
        self._check()
        begin, finish = self.funding_down
        if begin and START + STEP * begin <= self.now < START + STEP * finish:
            raise TransientDataError("funding offline")
        return [(t, r) for t, r in RATES if since <= t <= self.now]


def live_session(exchange, path, cycles):
    engine = make_engine()
    feed = PollingFeed(
        exchange,
        engine.required_history(),
        funding_symbols=engine.required_funding(),
        clock=lambda: exchange.now,
        sleep=exchange.sleep,
        backoff=BackoffPolicy(attempts=2, max_seconds=5),
        max_cycles=cycles,
    )
    return generate_outputs(RecordingAdapter(feed, path), engine)


def test_replayed_live_session_with_funding_is_identical(tmp_path):
    exchange = Perpetual(outage=(300, 306), jumps={60: STEP * 4})
    exchange.funding_down = (400, 430)
    recording = tmp_path / "s.jsonl"
    live = live_session(exchange, recording, cycles=500)
    assert generate_outputs(ReplayAdapter(recording), make_engine()) == live
    assert len(candidates(live)) > 5
    recorded = [decode(line) for line in recording.read_text().splitlines()]
    errors = [e for e in recorded if isinstance(e, SourceError) and "funding offline" in e.message]
    assert len(errors) == 1
    assert any(isinstance(e, CandleEvent) for e in recorded[recorded.index(errors[0]) :])


def test_clean_live_session_with_funding_matches_the_historical_backtest(tmp_path):
    live = candidates(live_session(Perpetual(), tmp_path / "s.jsonl", cycles=500))
    prices, rates = tmp_path / "history.csv", tmp_path / "funding.csv"
    write_candles(prices, CANDLES)
    write_funding(rates, RATES)
    adapter = CsvAdapter({SERIES: prices}, {SERIES.symbol: rates})
    historical = candidates(generate_outputs(adapter, make_engine()))

    first, last = START + STEP * LIVE_FROM, max(s.candle_close_time for s in live)
    assert len(live) > 5
    assert live == [s for s in historical if first < s.candle_close_time <= last]


def test_a_source_without_funding_is_refused():
    with pytest.raises(ValueError, match="funding"):
        PollingFeed(Exchange(), {SERIES: 4}, funding_symbols={SERIES.symbol})
