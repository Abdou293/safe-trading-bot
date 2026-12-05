import re
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

import tradingbot
from conftest import INSTRUMENT, SERIES, START, AlwaysLong, event
from tradingbot.domain.events import CandleKind, GapDetected, GapResolved
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.engine.outputs import (
    AlertKind,
    HealthAlert,
    SignalCandidate,
    SuppressedIdea,
    SuppressionReason,
)


def make_engine(*strategies):
    strategies = strategies or (AlwaysLong(),)
    return Engine([StrategyBinding(s, INSTRUMENT, SERIES) for s in strategies])


def feed(engine, events):
    return [output for item in events for output in engine.process(item)]


def reasons(outputs):
    return [o.reason for o in outputs if isinstance(o, SuppressedIdea)]


def alerts(outputs):
    return [o.kind for o in outputs if isinstance(o, HealthAlert)]


def test_ideas_during_warm_up_are_suppressed_with_a_reason():
    outputs = feed(make_engine(), [event(i) for i in range(5)])
    # Candle 0: too little data to evaluate. 1-2: partial window. 3-4: full window.
    assert reasons(outputs) == [SuppressionReason.WARM_UP] * 2
    assert sum(isinstance(o, SignalCandidate) for o in outputs) == 2


def test_history_only_warms_up_and_is_never_evaluated():
    strategy = AlwaysLong()
    engine = make_engine(strategy)
    assert feed(engine, [event(i, kind=CandleKind.HISTORY) for i in range(4)]) == []
    assert strategy.seen == []
    assert isinstance(engine.process(event(4))[0], SignalCandidate)


@pytest.mark.parametrize(
    "late", [{"delay": 61}, {"kind": CandleKind.BACKFILL}], ids=["delayed", "backfilled"]
)
def test_late_candles_cannot_produce_fresh_signals(late):
    engine = make_engine()
    feed(engine, [event(i) for i in range(4)])
    assert reasons(engine.process(event(4, **late))) == [SuppressionReason.LATE]


def test_delay_at_the_limit_is_still_fresh():
    engine = make_engine()
    feed(engine, [event(i) for i in range(4)])
    assert isinstance(engine.process(event(4, delay=60))[0], SignalCandidate)


def test_gap_resets_history_and_reports_detection_and_recovery():
    strategy = AlwaysLong()
    engine = make_engine(strategy)
    feed(engine, [event(i) for i in range(4)])
    outputs = feed(engine, [event(i) for i in (6, 7, 8, 9)])
    assert alerts(outputs) == [AlertKind.SERIES_RESET, AlertKind.SERIES_RECOVERED]
    assert reasons(outputs) == [SuppressionReason.GAP] * 2
    assert isinstance(outputs[-1], SignalCandidate)
    # No window ever spans the hole.
    for window in strategy.seen:
        pairs = zip(window.candles, window.candles[1:], strict=False)
        assert all(a.close_time == b.open_time for a, b in pairs)


def test_source_gap_events_become_health_alerts():
    engine = make_engine()
    outputs = feed(
        engine, [GapDetected(SERIES, START, START, START), GapResolved(SERIES, START, True)]
    )
    assert alerts(outputs) == [AlertKind.GAP_DETECTED, AlertKind.GAP_RESOLVED]


def test_duplicate_candles_are_ignored():
    strategy = AlwaysLong()
    engine = make_engine(strategy)
    feed(engine, [event(i) for i in range(4)])
    calls = len(strategy.seen)
    assert engine.process(event(3)) == []
    assert engine.process(event(1)) == []
    assert (engine.duplicates_ignored, len(strategy.seen)) == (2, calls)


def test_revised_candle_is_reported_and_not_applied():
    strategy = AlwaysLong()
    engine = make_engine(strategy)
    feed(engine, [event(i) for i in range(4)])
    assert alerts(engine.process(event(3, 105))) == [AlertKind.CANDLE_CONFLICT]
    engine.process(event(4))
    assert strategy.seen[-1].candles[-2].close == 100


def test_window_is_fixed_and_ends_at_the_current_candle():
    strategy = AlwaysLong(window=4)
    feed(make_engine(strategy), [event(i, 100 + i) for i in range(10)])
    assert max(len(w.candles) for w in strategy.seen) == 4
    for index, window in enumerate(strategy.seen, start=1):
        assert window.last.close == 100 + index  # never anything newer


def test_no_look_ahead_outputs_for_a_prefix_do_not_change():
    events = [event(i, 100 + (i * 7) % 11) for i in range(30)]
    full = feed(make_engine(), events)
    prefix = feed(make_engine(), events[:17])
    assert full[: len(prefix)] == prefix


def test_failing_strategy_does_not_stop_the_others():
    class Broken(AlwaysLong):
        name = "broken"

        def on_candle(self, window, instrument):
            raise RuntimeError("boom")

    outputs = feed(make_engine(Broken(), AlwaysLong()), [event(i) for i in range(4)])
    assert AlertKind.STRATEGY_ERROR in alerts(outputs)
    assert isinstance(outputs[-1], SignalCandidate)


def test_unbound_series_is_a_configuration_error():
    other = replace(SERIES, symbol="ETH/USDT:USDT")
    with pytest.raises(ValueError, match="no strategy"):
        make_engine().process(event(0, series=other))


def test_custom_signal_delay():
    engine = Engine([StrategyBinding(AlwaysLong(), INSTRUMENT, SERIES)], timedelta(seconds=5))
    feed(engine, [event(i) for i in range(4)])
    assert reasons(engine.process(event(4, delay=6))) == [SuppressionReason.LATE]


@pytest.mark.parametrize("package", ["domain", "engine", "strategies"])
def test_core_never_reads_the_system_clock(package):
    forbidden = re.compile(r"\.now\(|\.utcnow\(|\.today\(|time\.time\(|time\.monotonic\(")
    root = Path(tradingbot.__file__).parent / package
    offenders = [p.name for p in root.rglob("*.py") if forbidden.search(p.read_text("utf-8"))]
    assert offenders == []
