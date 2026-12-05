"""Command line entry point.

``python -m tradingbot.app.cli demo`` runs the engine on synthetic data. No keys, no
network, and the output says nothing about profitability.
"""

import argparse
import asyncio
import contextlib
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from tradingbot.app.config import load_config
from tradingbot.app.control import Controller
from tradingbot.app.live import run_live
from tradingbot.backtest.dataset import Dataset, create_synthetic
from tradingbot.backtest.download import download
from tradingbot.backtest.experiment import run_plan
from tradingbot.backtest.plan import load_plan
from tradingbot.backtest.report import git_revision, write_report
from tradingbot.data.ccxt_adapter import CcxtFetcher
from tradingbot.data.polling import utc_now
from tradingbot.data.simulated import SimulatedAdapter, generate_candles
from tradingbot.engine.outputs import SignalCandidate, SuppressedIdea
from tradingbot.engine.runner import ListSink, run
from tradingbot.persistence.store import Store
from tradingbot.signals.outbox import ConsoleSender

DEFAULT_CONFIG = Path("config/strategies.example.yaml")
DEFAULT_DATABASE = Path("data/runtime/bot.db")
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


async def signals(config_path: Path, database: Path) -> None:
    """Live signal mode on public data. Messages are printed; no order is ever placed."""
    config = load_config(config_path)
    store = Store.sqlite(database)
    fetcher = CcxtFetcher(config.exchange)
    try:
        await run_live(config, store, fetcher, ConsoleSender())
    finally:
        await fetcher.close()
        store.close()


def control(config_path: Path, database: Path, action: str, account: str | None) -> list[str]:
    """Local switches and status. Works while the signal process is running."""
    config = load_config(config_path)
    store = Store.sqlite(database)
    controller = Controller(store, config.accounts)
    now = utc_now()
    try:
        if action == "reset-account":
            if account is None:
                raise SystemExit("reset-account needs --account")
            controller.reset_account(account, now)
        elif action != "status":
            getattr(controller, action)(now)
        lines = [f"paused: {controller.paused()}", f"kill switch: {controller.killed()}"]
        for item in config.accounts:
            view, progress, locks = controller.status(item.name, now)
            lines.append(
                f"[{item.name}] equity {view.equity:.2f}, today {view.day_pnl:+.2f}, "
                f"open risk {view.open_risk:.2f}, trades today {view.trades_today}, "
                f"blocked by: {', '.join(locks) or 'nothing'}, "
                f"payout eligible: {progress.eligible}"
            )
        return lines
    finally:
        store.close()


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tradingbot")
    commands = parser.add_subparsers(dest="command", required=True)
    demo_parser = commands.add_parser("demo", help="run the engine on synthetic data")
    demo_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    demo_parser.add_argument("--candles", type=int, default=3000)
    demo_parser.add_argument("--seed", type=int, default=7)
    for name, text in (
        ("signals", "live signals from public data, printed to the console"),
        ("control", "status, pause, resume, kill switch and account reset"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
        sub.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
        if name == "control":
            sub.add_argument(
                "action",
                choices=["status", "pause", "resume", "kill", "unkill", "reset-account"],
            )
            sub.add_argument("--account")
    for name, text in (
        ("download", "download public historical data for a backtest plan"),
        ("synthesize", "create SYNTHETIC data for a backtest plan"),
        ("backtest", "run a backtest plan and write the report"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--plan", type=Path, default=Path("config/backtest.yaml"))
        sub.add_argument("--data", type=Path, required=True, help="data directory")
        if name == "backtest":
            sub.add_argument("--out", type=Path, default=Path("reports/backtest"))
            sub.add_argument("--workers", type=int, default=None)
    args = parser.parse_args(argv)
    if args.command == "demo":
        print("\n".join(demo(args.config, args.candles, args.seed)))
        return
    if args.command == "signals":
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(signals(args.config, args.database))
        return
    if args.command == "control":
        print("\n".join(control(args.config, args.database, args.action, args.account)))
        return

    plan = load_plan(args.plan)
    if args.command == "download":
        download(plan, args.data)
    elif args.command == "synthesize":
        create_synthetic(plan, args.data)
        print(f"synthetic data written to {args.data}")
    else:
        data = Dataset(args.data)
        revision = git_revision(Path.cwd())
        results = run_plan(plan, data, workers=args.workers)
        report = write_report(
            args.out,
            plan,
            data,
            results,
            trades_directory=Path("reports/trades") / args.data.name,
            revision=revision,
        )
        print(f"report written to {report}")


if __name__ == "__main__":
    main()
