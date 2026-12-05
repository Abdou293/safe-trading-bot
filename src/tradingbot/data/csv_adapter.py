"""Historical candles from CSV files.

Columns: ``timestamp,open,high,low,close,volume``. The timestamp is the candle open, as
epoch milliseconds or ISO 8601 with an explicit offset.
"""

import csv
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from tradingbot.data.base import DataSourceError
from tradingbot.data.ordering import chronological
from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.events import CandleEvent, FundingEvent, MarketEvent
from tradingbot.domain.money import to_decimal
from tradingbot.domain.timeframe import EPOCH

COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")


def parse_timestamp(text: str) -> datetime:
    text = text.strip()
    if text.isdigit():
        return EPOCH + timedelta(milliseconds=int(text))
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"timestamp has no time zone: {text}")
    return moment.astimezone(UTC)


def load_candles(path: Path, series: SeriesKey) -> list[Candle]:
    """Read a file in its own order. Duplicates and gaps are left for the engine."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = set(COLUMNS) - set(reader.fieldnames or ())
        if missing:
            raise DataSourceError(f"{path.name}: missing columns {sorted(missing)}")
        candles = []
        for row in reader:
            try:
                candles.append(
                    Candle(
                        series,
                        parse_timestamp(row["timestamp"]),
                        *(to_decimal(row[column].strip()) for column in COLUMNS[1:]),
                    )
                )
            except (ValueError, ArithmeticError, AttributeError) as error:
                raise DataSourceError(f"{path.name}, line {reader.line_num}: {error}") from error
    return candles


def load_funding(path: Path) -> list[tuple[datetime, Decimal]]:
    """Columns: ``timestamp,rate``."""
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            (parse_timestamp(row["timestamp"]), to_decimal(row["rate"]))
            for row in csv.DictReader(handle)
        ]


class CsvAdapter:
    def __init__(
        self, files: Mapping[SeriesKey, Path], funding: Mapping[str, Path] | None = None
    ) -> None:
        self._files = dict(files)
        self._funding = dict(funding or {})

    async def stream(self, series: Sequence[SeriesKey]) -> AsyncIterator[MarketEvent]:
        candles: list[Candle] = []
        for key in series:
            if key not in self._files:
                raise DataSourceError(f"no CSV file configured for {key}")
            candles.extend(load_candles(self._files[key], key))
        funding = sorted(
            (moment, symbol, rate)
            for symbol in {key.symbol for key in series} & set(self._funding)
            for moment, rate in load_funding(self._funding[symbol])
        )
        position = 0
        for candle in chronological(candles):
            while position < len(funding) and funding[position][0] <= candle.close_time:
                moment, symbol, rate = funding[position]
                yield FundingEvent(symbol, moment, rate, received_at=moment)
                position += 1
            yield CandleEvent(candle, received_at=candle.close_time)
