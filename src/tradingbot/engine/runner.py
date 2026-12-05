"""Connects a data adapter to the engine and a sink. Identical in every mode."""

from collections.abc import Sequence
from typing import Protocol

from tradingbot.data.base import DataAdapter
from tradingbot.engine.engine import Engine
from tradingbot.engine.outputs import EngineOutput


class OutputSink(Protocol):
    def handle(self, output: EngineOutput) -> None: ...


class ListSink:
    """Keeps outputs in memory (tests, demo, backtests)."""

    def __init__(self) -> None:
        self.outputs: list[EngineOutput] = []

    def handle(self, output: EngineOutput) -> None:
        self.outputs.append(output)


async def run(adapter: DataAdapter, engine: Engine, sinks: Sequence[OutputSink]) -> None:
    async for event in adapter.stream(list(engine.required_history())):
        for output in engine.process(event):
            for sink in sinks:
                sink.handle(output)
