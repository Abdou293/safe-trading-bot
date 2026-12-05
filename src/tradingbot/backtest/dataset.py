"""A backtest data directory: candle and funding CSV files plus a manifest.

The manifest records where the data came from and a checksum of every file, so a report
can state exactly which data produced it.
"""

import csv
import hashlib
import itertools
import json
import random
from collections.abc import Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from tradingbot.backtest.funding import FundingSchedule
from tradingbot.backtest.plan import BacktestPlan
from tradingbot.data.base import DataSourceError
from tradingbot.data.csv_adapter import COLUMNS, load_candles, load_funding
from tradingbot.data.simulated import generate_candles
from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import to_decimal
from tradingbot.domain.timeframe import EPOCH, Timeframe

MANIFEST = "manifest.json"


def slug(symbol: str) -> str:
    return symbol.split(":")[0].replace("/", "")


def candle_path(directory: Path, series: SeriesKey) -> Path:
    return directory / f"{slug(series.symbol)}-{series.timeframe.value}.csv"


def funding_path(directory: Path, symbol: str) -> Path:
    return directory / f"{slug(symbol)}-funding.csv"


def _milliseconds(moment: datetime) -> int:
    return (moment - EPOCH) // timedelta(milliseconds=1)


def write_candles(path: Path, candles: Iterable[Candle]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(COLUMNS)
        for c in candles:
            writer.writerow([_milliseconds(c.open_time), c.open, c.high, c.low, c.close, c.volume])


def write_funding(path: Path, entries: Sequence[tuple[datetime, Decimal]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["timestamp", "rate"])
        for moment, rate in entries:
            writer.writerow([_milliseconds(moment), f"{rate:f}"])


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_manifest(
    directory: Path,
    *,
    synthetic: bool,
    source: str,
    instruments: dict[str, Instrument],
    funding: dict[str, str],
) -> None:
    files = {}
    for path in sorted(directory.glob("*.csv")):
        with path.open(encoding="utf-8") as handle:
            rows = sum(1 for _ in handle) - 1
        files[path.name] = {"sha256": checksum(path), "rows": rows}
    manifest = {
        "synthetic": synthetic,
        "source": source,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "funding": funding,
        "instruments": {
            symbol: {k: str(v) for k, v in asdict(item).items() if k != "symbol"}
            for symbol, item in instruments.items()
        },
        "files": files,
    }
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


class Dataset:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        path = directory / MANIFEST
        if not path.exists():
            raise DataSourceError(f"no {MANIFEST} in {directory}: download or create data first")
        self.manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))

    def verify(self) -> None:
        for name, info in self.manifest["files"].items():
            if checksum(self.directory / name) != info["sha256"]:
                raise DataSourceError(f"{name} does not match its checksum in the manifest")

    def instrument(self, symbol: str) -> Instrument:
        values = self.manifest["instruments"][symbol]
        return Instrument(symbol, **{k: to_decimal(v) for k, v in values.items()})

    def path(self, series: SeriesKey) -> Path:
        return candle_path(self.directory, series)

    def candles(self, series: SeriesKey) -> list[Candle]:
        candles = load_candles(self.path(series), series)
        if any(a.open_time >= b.open_time for a, b in itertools.pairwise(candles)):
            raise DataSourceError(f"{series}: candles are not strictly increasing")
        return candles

    def funding(self, symbol: str, start: datetime, end: datetime) -> FundingSchedule:
        if self.manifest["funding"].get(symbol) != "historical":
            return FundingSchedule.fixed(start, end)
        return FundingSchedule.historical(load_funding(funding_path(self.directory, symbol)))

    def funding_file(self, symbol: str) -> Path | None:
        """Historical funding rates, or None when only an assumed rate is available."""
        if self.manifest["funding"].get(symbol) != "historical":
            return None
        return funding_path(self.directory, symbol)


def aggregate(candles: Sequence[Candle], timeframe: Timeframe) -> list[Candle]:
    """Build complete higher-timeframe candles from contiguous finer ones."""
    if not candles:
        return []
    source = candles[0].series
    per_bar = timeframe.minutes // source.timeframe.minutes
    series = SeriesKey(source.symbol, timeframe)
    groups: dict[datetime, list[Candle]] = {}
    for item in candles:
        groups.setdefault(timeframe.floor(item.open_time), []).append(item)
    return [
        Candle(
            series,
            open_time,
            group[0].open,
            max(c.high for c in group),
            min(c.low for c in group),
            group[-1].close,
            sum((c.volume for c in group), Decimal(0)),
        )
        for open_time, group in sorted(groups.items())
        if len(group) == per_bar
    ]


def create_synthetic(plan: BacktestPlan, directory: Path, seed: int = 7) -> None:
    """SYNTHETIC random-walk data in the same layout as downloaded data."""
    directory.mkdir(parents=True, exist_ok=True)
    start = plan.moment(plan.warmup_start)
    base = plan.execution_timeframe
    count = (plan.moment(plan.end) - start) // base.duration
    instruments = {}
    for symbol in plan.symbols:
        price = Decimal(random.Random(f"{seed}:{symbol}").randint(1000, 60000))
        instruments[symbol] = Instrument(
            symbol, Decimal("0.01"), Decimal("0.001"), Decimal("0.001"), Decimal(20)
        )
        finest = generate_candles(
            SeriesKey(symbol, base),
            instruments[symbol],
            start,
            count,
            seed=seed,
            start_price=price,
            volatility=0.0007,
        )
        for timeframe in plan.timeframes():
            series = SeriesKey(symbol, timeframe)
            data = finest if timeframe == base else aggregate(finest, timeframe)
            write_candles(candle_path(directory, series), data)
    write_manifest(
        directory,
        synthetic=True,
        source=f"synthetic random walk, seed {seed}",
        instruments=instruments,
        funding=dict.fromkeys(plan.symbols, "fixed"),
    )
