"""Command line entry point.

``python -m tradingbot.app.cli demo`` runs the engine on synthetic data. No keys, no
network, and the output says nothing about profitability.
"""

import argparse
import asyncio
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from tradingbot.app.config import load_config
from tradingbot.data.simulated import SimulatedAdapter, generate_candles
from tradingbot.engine.outputs import SignalCandidate, SuppressedIdea
from tradingbot.engine.runner import ListSink, run

DEFAULT_CONFIG = Path("config/strategies.example.yaml")
START_PRICES = {"BTC/USDT:USDT": Decimal(60000), "ETH/USDT:USDT": Decimal(3000)}


def demo(config_path: Path, candles: int, seed: int) -> list[str]:
    config = load_config(config_path)
    engine = config.build_engine()
    instruments = config.offline_instruments()
    data = {
        series: generate_candles(
            series,
            instruments[series.symbol],
            datetime(2026, 1, 1, tzinfo=UTC),
            candles,
            seed=seed,
            start_price=START_PRICES.get(series.symbol, Decimal(100)),
        )
        for series in engine.required_history()
    }
    sink = ListSink()
    asyncio.run(run(SimulatedAdapter(data), engine, [sink]))

    signals = [o for o in sink.outputs if isinstance(o, SignalCandidate)]
    suppressed = Counter(o.reason.value for o in sink.outputs if isinstance(o, SuppressedIdea))
    lines = [
        "SYNTHETIC DATA - demonstration only, not market results",
        f"candles per series: {candles}",
        f"signal candidates: {len(signals)}",
        f"suppressed ideas: {dict(suppressed)}",
        "last candidates:",
    ]
    for output in signals[-5:]:
        idea = output.idea
        targets = ", ".join(f"{target:f}" for target in idea.targets)
        lines.append(
            f"  {output.candle_close_time:%Y-%m-%d %H:%M} {output.series} {output.strategy} "
            f"{idea.direction.value} entry={idea.entry:f} stop={idea.stop:f} targets=[{targets}]"
        )
    return lines


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tradingbot")
    commands = parser.add_subparsers(dest="command", required=True)
    demo_parser = commands.add_parser("demo", help="run the engine on synthetic data")
    demo_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    demo_parser.add_argument("--candles", type=int, default=3000)
    demo_parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    print("\n".join(demo(args.config, args.candles, args.seed)))


if __name__ == "__main__":
    main()
