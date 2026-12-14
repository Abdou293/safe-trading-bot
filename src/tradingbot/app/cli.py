"""Command line entry point.

``python -m tradingbot.app.cli demo`` runs the engine on synthetic data. No keys, no
network, and the output says nothing about profitability.
"""

import argparse
import asyncio
import contextlib
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from telegram import Bot
from telegram.error import TelegramError

from tradingbot.app.bot import run_with_telegram
from tradingbot.app.config import AppConfig, ExecutionMode, load_config
from tradingbot.app.control import Controller
from tradingbot.app.live import run_live
from tradingbot.app.logs import setup_logging
from tradingbot.app.secrets import MissingSecret, telegram_secrets, testnet_secrets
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
from tradingbot.execution.executor import Executor
from tradingbot.execution.guard import LiveExecutionRefused
from tradingbot.execution.models import OrderRejected
from tradingbot.execution.paper import PaperBroker
from tradingbot.execution.testnet import TestnetBroker
from tradingbot.journal.records import records, to_csv
from tradingbot.persistence.store import Store
from tradingbot.signals.outbox import ConsoleSender, Dispatcher

DEFAULT_CONFIG = Path("config/strategies.example.yaml")
DEFAULT_DATABASE = Path("data/runtime/bot.db")
DEMO_CONFIG = Path("config/demo.yaml")
DEMO_DATABASE = Path("data/demo/demo.db")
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


async def build_executor(config: AppConfig, store: Store) -> Executor | None:
    """``None`` unless paper or testnet execution is switched on."""
    execution = config.execution
    if execution.mode is ExecutionMode.OFF:
        return None
    broker: PaperBroker | TestnetBroker
    if execution.mode is ExecutionMode.PAPER:
        broker = PaperBroker(execution.slippage_bps)
    else:
        secrets = testnet_secrets()
        broker = TestnetBroker(secrets.key, secrets.secret)
        try:
            await broker.verify_key()
        except BaseException:
            await broker.close()
            raise
    assert execution.account is not None
    return Executor(
        store,
        broker,
        execution.account,
        latency=timedelta(seconds=config.tracking_latency_seconds),
        max_delay=timedelta(seconds=config.max_signal_delay_seconds),
    )


async def signals(config_path: Path, database: Path, telegram: bool) -> None:
    """Live signal mode on public data. Orders only if paper or testnet is switched on."""
    try:
        config = load_config(config_path)
    except ValueError as error:  # includes a refused execution mode
        raise SystemExit(f"failed: {config_path}: {error}") from None
    try:
        secrets = telegram_secrets() if telegram else None
    except MissingSecret as error:
        raise SystemExit(f"failed: {error}") from None
    setup_logging()
    store = Store.sqlite(database)
    fetcher = CcxtFetcher(config.exchange)
    executor = None
    try:
        try:
            executor = await build_executor(config, store)
        except (MissingSecret, LiveExecutionRefused, OrderRejected) as error:
            raise SystemExit(f"failed: {error}") from None
        print(f"execution: {config.execution.mode.value}")
        if secrets:
            screenshots = database.parent / "screenshots"
            await run_with_telegram(config, store, fetcher, secrets, screenshots, executor)
        else:
            dispatcher = Dispatcher(store, ConsoleSender())
            await run_live(config, store, fetcher, dispatcher, executor=executor)
    finally:
        if executor and isinstance(executor.broker, TestnetBroker):
            await executor.broker.close()
        await fetcher.close()
        store.close()


async def telegram_chats() -> list[str]:
    """Chats that recently wrote to the bot, to find the ID for ``.env``."""
    secrets = telegram_secrets(need_chat=False)
    async with Bot(secrets.token) as bot:
        updates = await bot.get_updates()
    found = {u.effective_chat.id: u.effective_chat.type for u in updates if u.effective_chat}
    if not found:
        return ["No messages found. Send any message to your bot, then run this again."]
    return [f"TELEGRAM_CHAT_ID={chat}  ({kind} chat)" for chat, kind in found.items()]


async def telegram_test() -> list[str]:
    secrets = telegram_secrets()
    async with Bot(secrets.token) as bot:
        await bot.send_message(secrets.chat_id, "Safe Trading Bot: test message.")
    return ["Test message sent. Check your Telegram chat."]


def export_journal(config_path: Path, database: Path, out: Path) -> list[str]:
    config = load_config(config_path)
    store = Store.sqlite(database)
    try:
        with store.transaction() as tx:
            rows = records(tx, config.accounts)
    finally:
        store.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_csv(rows), encoding="utf-8")
    return [f"{len(rows)} rows written to {out}"]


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


def dashboard(config_path: Path, database: Path, demo_mode: bool, port: int) -> int:
    """Run the web dashboard, reachable from this computer only."""
    from tradingbot import dashboard as package

    script = Path(package.__file__).with_name("app.py")
    command = [
        *(sys.executable, "-m", "streamlit", "run", str(script)),
        *("--server.address", "127.0.0.1", "--server.port", str(port)),
        *("--browser.gatherUsageStats", "false", "--server.maxUploadSize", "10"),
        *("--", "--config", str(config_path), "--database", str(database)),
    ]
    if demo_mode:
        command.append("--demo")
    return subprocess.call(command)


def health_api(config_path: Path, database: Path, port: int) -> None:
    """Serve ``GET /health`` on this computer only."""
    import uvicorn

    from tradingbot.api.health import create_app

    uvicorn.run(create_app(load_config(config_path), database), host="127.0.0.1", port=port)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tradingbot")
    commands = parser.add_subparsers(dest="command", required=True)
    demo_parser = commands.add_parser("demo", help="run the engine on synthetic data")
    demo_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    demo_parser.add_argument("--candles", type=int, default=3000)
    demo_parser.add_argument("--seed", type=int, default=7)
    for name, text in (
        ("signals", "live signals from public data, to the console or Telegram"),
        ("control", "status, pause, resume, kill switch and account reset"),
        ("journal", "export the trade journal as CSV"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
        sub.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
        if name == "signals":
            sub.add_argument("--telegram", action="store_true", help="deliver and control")
        if name == "journal":
            sub.add_argument("--out", type=Path, default=Path("reports/journal.csv"))
        if name == "control":
            sub.add_argument(
                "action",
                choices=["status", "pause", "resume", "kill", "unkill", "reset-account"],
            )
            sub.add_argument("--account")
    web = commands.add_parser("dashboard", help="web dashboard on this computer")
    web.add_argument("--demo", action="store_true", help="synthetic data, read-only")
    web.add_argument("--config", type=Path)
    web.add_argument("--database", type=Path)
    web.add_argument("--port", type=int, default=8501)
    api = commands.add_parser("health-api", help="read-only health endpoint")
    api.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    api.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    api.add_argument("--port", type=int, default=8000)
    commands.add_parser("telegram-chats", help="find your chat ID after messaging the bot")
    commands.add_parser("telegram-test", help="send a test message to your chat")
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
    if args.command == "dashboard":
        config = args.config or (DEMO_CONFIG if args.demo else DEFAULT_CONFIG)
        database = args.database or (DEMO_DATABASE if args.demo else DEFAULT_DATABASE)
        # The demo writes its own file, so it must never be pointed at the real one.
        if args.demo and database.resolve() == DEFAULT_DATABASE.resolve():
            raise SystemExit("failed: the demo cannot use the real database")
        with contextlib.suppress(KeyboardInterrupt):
            raise SystemExit(dashboard(config, database, args.demo, args.port))
        return
    if args.command == "health-api":
        health_api(args.config, args.database, args.port)
        return
    if args.command == "signals":
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(signals(args.config, args.database, args.telegram))
        return
    if args.command.startswith("telegram-"):
        action = telegram_chats if args.command == "telegram-chats" else telegram_test
        try:
            print("\n".join(asyncio.run(action())))
        except (MissingSecret, TelegramError) as error:
            raise SystemExit(f"failed: {error}") from None
        return
    if args.command == "journal":
        print("\n".join(export_journal(args.config, args.database, args.out)))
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
