"""Signal generation for backtests: the same engine and runner as live mode."""

import asyncio

from tradingbot.data.base import DataAdapter
from tradingbot.engine.engine import Engine
from tradingbot.engine.outputs import EngineOutput, SignalCandidate
from tradingbot.engine.runner import ListSink, run


def generate_outputs(adapter: DataAdapter, engine: Engine) -> list[EngineOutput]:
    sink = ListSink()
    asyncio.run(run(adapter, engine, [sink]))
    return sink.outputs


def candidates(outputs: list[EngineOutput]) -> list[SignalCandidate]:
    return [output for output in outputs if isinstance(output, SignalCandidate)]
