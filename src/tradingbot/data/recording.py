"""Record a session's events to JSON lines and replay them exactly."""

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import fields
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from tradingbot.data.base import DataAdapter, DataSourceError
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
from tradingbot.domain.timeframe import Timeframe

_TYPES = {
    cls.__name__: cls
    for cls in (
        CandleEvent,
        GapDetected,
        GapResolved,
        FeedStale,
        FeedRecovered,
        SourceError,
        FundingEvent,
    )
}
_TIMES = {"missing_from", "missing_to", "at", "expected_open", "received_at", "settled_at"}
_PRICES = ("open", "high", "low", "close", "volume")


def _series(data: dict[str, str]) -> SeriesKey:
    return SeriesKey(data["symbol"], Timeframe(data["timeframe"]))


def encode(event: MarketEvent) -> str:
    body: dict[str, Any] = {"type": type(event).__name__}
    if isinstance(event, FundingEvent):
        body.update(
            symbol=event.symbol,
            rate=str(event.rate),
            settled_at=event.settled_at.isoformat(),
            received_at=event.received_at.isoformat(),
        )
        return json.dumps(body, sort_keys=True)
    series = event.series
    body["series"] = {"symbol": series.symbol, "timeframe": series.timeframe.value}
    for item in fields(event):
        value = getattr(event, item.name)
        if item.name == "candle":
            body["candle"] = {"open_time": value.open_time.isoformat()}
            body["candle"].update({name: str(getattr(value, name)) for name in _PRICES})
        elif item.name != "series":
            body[item.name] = value.isoformat() if isinstance(value, datetime) else value
    return json.dumps(body, sort_keys=True)


def decode(line: str) -> MarketEvent:
    body = json.loads(line)
    cls = _TYPES[body.pop("type")]
    if cls is FundingEvent:
        return FundingEvent(
            body["symbol"],
            datetime.fromisoformat(body["settled_at"]),
            Decimal(body["rate"]),
            datetime.fromisoformat(body["received_at"]),
        )
    series = _series(body.pop("series"))
    values: dict[str, Any] = {
        name: datetime.fromisoformat(value) if name in _TIMES else value
        for name, value in body.items()
        if name != "candle"
    }
    if cls is CandleEvent:
        raw = body["candle"]
        values["candle"] = Candle(
            series,
            datetime.fromisoformat(raw["open_time"]),
            *(Decimal(raw[name]) for name in _PRICES),
        )
        values["kind"] = CandleKind(values["kind"])
    else:
        values["series"] = series
    return cls(**values)


class RecordingAdapter:
    """Wraps an adapter and appends every event to a file before passing it on."""

    def __init__(self, inner: DataAdapter, path: Path) -> None:
        self._inner = inner
        self._path = path

    async def stream(self, series: Sequence[SeriesKey]) -> AsyncIterator[MarketEvent]:
        with self._path.open("a", encoding="utf-8", newline="\n") as handle:
            async for event in self._inner.stream(series):
                handle.write(encode(event) + "\n")
                handle.flush()
                yield event


class ReplayAdapter:
    def __init__(self, path: Path) -> None:
        self._path = path

    async def stream(self, series: Sequence[SeriesKey]) -> AsyncIterator[MarketEvent]:
        wanted = set(series)
        symbols = {key.symbol for key in wanted}
        with self._path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, start=1):
                try:
                    event = decode(line)
                except (ValueError, KeyError, TypeError, ArithmeticError) as error:
                    raise DataSourceError(f"{self._path.name}, line {number}: {error}") from error
                if isinstance(event, FundingEvent):
                    if event.symbol in symbols:
                        yield event
                elif event.series in wanted:
                    yield event
