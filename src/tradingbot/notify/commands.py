"""The chat commands, independent of any chat service.

``unkill`` and ``reset-account`` are deliberately absent: they need the host.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation

from tradingbot.app.config import AppConfig
from tradingbot.app.control import Controller, ReportError
from tradingbot.app.strategies import SettingError, StrategySettings
from tradingbot.domain.timeframe import Timeframe
from tradingbot.journal.records import records
from tradingbot.persistence.store import JournalEntry, Store
from tradingbot.signals.outbox import MessageStatus

HELP = """Commands:
/status - switches, data and strategies
/signals - latest signals
/risk - rules per account
/journal [n] - latest journal rows
/fill <id> <qty> <price> [account]
/exit <id> <price> [qty] [fee] [account]
/skip <id> [account]
/note <id> <text>
/toggle <strategy> <on|off> [symbol]
/set <strategy> <param> <value> [symbol]
/pause  /resume  /kill
<id> may be the first 4 characters. A photo with an ID as caption is stored as a screenshot.
The kill switch can only be lifted on the host."""


class UsageError(ValueError):
    pass


class Commands:
    def __init__(
        self,
        store: Store,
        config: AppConfig,
        *,
        on_settings_changed: Callable[[], None] = lambda: None,
    ) -> None:
        self._store = store
        self._config = config
        self.controller = Controller(store, config.accounts)
        self._settings = StrategySettings(store, config)
        self._on_settings_changed = on_settings_changed

    def run(self, text: str, at: datetime) -> str:
        """Execute one command and return the reply. Bad input changes nothing."""
        parts = text.strip().split()
        if not parts or not parts[0].startswith("/"):
            return "Send /help for the list of commands."
        name = parts[0][1:].split("@")[0].lower()
        handler = getattr(self, f"_cmd_{name}", None)
        if handler is None:
            return f"Unknown command /{name}. Send /help."
        try:
            return handler(parts[1:], at)
        except (UsageError, ReportError, SettingError) as error:
            return f"Not done: {error}"

    def first_time(self, update_id: int, at: datetime) -> bool:
        """False if this chat update was handled before, e.g. just before a crash."""
        with self._store.transaction() as tx:
            return tx.record(
                JournalEntry(f"update:{update_id}", at, "chat", "command received", "-")
            )

    def note_stranger(self, chat_id: int, at: datetime) -> None:
        with self._store.transaction() as tx:
            tx.record(
                JournalEntry(
                    f"stranger:{chat_id}:{at.date()}",
                    at,
                    "chat",
                    f"ignored a message from chat {chat_id}",
                    "-",
                )
            )

    # -- information ---------------------------------------------------------------------

    def _cmd_help(self, args: list[str], at: datetime) -> str:
        return HELP

    _cmd_start = _cmd_help

    def _cmd_status(self, args: list[str], at: datetime) -> str:
        with self._store.transaction() as tx:
            cursors = tx.cursors()
            active = len(tx.active_signals())
            waiting = len(tx.messages(MessageStatus.PENDING))
            unsure = len(tx.messages(MessageStatus.UNCERTAIN, MessageStatus.FAILED))
        lines = [
            f"Signals: {self._switches()}",
            f"Automatic orders: {self._config.execution.mode.value}",
            f"Active signals: {active}",
            f"Messages waiting: {waiting}, uncertain or refused: {unsure}",
        ]
        minutes = [t for key, t in cursors.items() if key.timeframe is Timeframe.M1]
        if minutes:
            age = int((at - min(minutes)).total_seconds())
            lines.append(f"Oldest 1m data: {min(minutes):%Y-%m-%d %H:%M} UTC ({age}s ago)")
        else:
            lines.append("No market data yet.")
        lines.append("Strategies:")
        for entry, changes in self._settings.current():
            state = "on" if entry.enabled else "off"
            line = f"  {entry.name} {entry.symbol} {entry.timeframe.value}: {state}"
            params = {k: v for k, v in changes.items() if k != "enabled"}
            if params:
                line += " (changed: " + ", ".join(f"{k}={v}" for k, v in params.items()) + ")"
            lines.append(line)
        return "\n".join(lines)

    def _switches(self) -> str:
        if self.controller.killed():
            return "KILL SWITCH ON"
        return "paused" if self.controller.paused() else "running"

    def _cmd_signals(self, args: list[str], at: datetime) -> str:
        with self._store.transaction() as tx:
            latest = tx.signals()[-5:]
        if not latest:
            return "No signals yet."
        lines = []
        for s in latest:
            state = s.outcome or s.status.value
            hit = f", targets hit {s.targets_hit}" if s.targets_hit else ""
            lines.append(
                f"{s.id[:8]} {s.candle_close_time:%m-%d %H:%M} {s.direction.value} "
                f"{s.series} {s.strategy}\n  entry {s.entry:f} stop {s.stop:f}: {state}{hit}"
            )
        return "\n".join(lines)

    def _cmd_risk(self, args: list[str], at: datetime) -> str:
        blocks = []
        for account in self._config.accounts:
            view, progress, locks = self.controller.status(account.name, at)
            lines = [
                f"[{account.name}] blocked by: {', '.join(locks) or 'nothing'}",
                f"  equity {view.equity:.2f} (reported only {view.confirmed_equity:.2f})",
                f"  today {view.day_pnl:+.2f}"
                + (f" of -{view.daily_limit:.2f}" if view.daily_limit is not None else ""),
                f"  open risk {view.open_risk:.2f}",
            ]
            if view.drawdown_floor is not None:
                lines.append(f"  drawdown floor {view.drawdown_floor:.2f}")
            limit = account.max_trades_per_day
            lines.append(f"  trades today {view.trades_today}" + (f"/{limit}" if limit else ""))
            if progress.target is not None:
                lines.append(
                    f"  payout: profit {progress.profit:.2f} of {progress.target:.2f}, days "
                    f"{progress.trading_days}/{progress.min_trading_days}, consistency "
                    f"{'ok' if progress.consistency_ok else 'not met'}"
                )
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def _cmd_journal(self, args: list[str], at: datetime) -> str:
        count = 10
        if args:
            if not args[0].isdigit():
                raise UsageError("/journal [number]")
            count = max(1, min(int(args[0]), 30))
        with self._store.transaction() as tx:
            rows = records(tx, self._config.accounts)[-count:]
        if not rows:
            return "The journal is empty."
        lines = []
        for r in rows:
            result = "" if r.pnl is None else f" pnl {r.pnl:+.2f} ({r.r_multiple:+}R)"
            if r.assumed_pnl is not None:
                result += f" assumed {r.assumed_pnl:+.2f}"
            why = f": {r.reason}" if r.status in ("blocked", "suppressed") else ""
            lines.append(
                f"{r.signal_id[:8]} {r.time:%m-%d %H:%M} {r.direction} {r.symbol} "
                f"{r.account} {r.status}{why}{result}"
            )
        return "\n".join(lines)

    # -- reports -------------------------------------------------------------------------

    def _cmd_fill(self, args: list[str], at: datetime) -> str:
        if len(args) not in (3, 4):
            raise UsageError("/fill <id> <qty> <price> [account]")
        signal_id = self.controller.find_signal(args[0])
        account = self._account(args[3:])
        qty, price = _number(args[1]), _number(args[2])
        self.controller.report_fill(account, signal_id, qty, price, at)
        return f"[{account}] {signal_id[:8]} filled {qty:f} at {price:f}."

    def _cmd_exit(self, args: list[str], at: datetime) -> str:
        usage = "/exit <id> <price> [qty] [fee] [account]"
        if not 2 <= len(args) <= 5:
            raise UsageError(usage)
        rest = args[2:]
        names = {a.name for a in self._config.accounts}
        named = [rest.pop()] if rest and rest[-1] in names else []
        if len(rest) > 2:
            raise UsageError(usage)
        signal_id = self.controller.find_signal(args[0])
        account = self._account(named)
        extra = dict(zip(("qty", "fee"), map(_number, rest), strict=False))
        self.controller.report_exit(account, signal_id, _number(args[1]), at, **extra)
        view, _, locks = self.controller.status(account, at)
        blocked = f" Blocked by: {', '.join(locks)}." if locks else ""
        return f"[{account}] {signal_id[:8]} exit stored. Today {view.day_pnl:+.2f}.{blocked}"

    def _cmd_skip(self, args: list[str], at: datetime) -> str:
        if len(args) not in (1, 2):
            raise UsageError("/skip <id> [account]")
        signal_id = self.controller.find_signal(args[0])
        account = self._account(args[1:])
        self.controller.report_skip(account, signal_id, at)
        return f"[{account}] {signal_id[:8]} skipped."

    def _cmd_note(self, args: list[str], at: datetime) -> str:
        if len(args) < 2:
            raise UsageError("/note <id> <text>")
        signal_id = self.controller.find_signal(args[0])
        self.controller.add_note(signal_id, " ".join(args[1:]), at)
        return f"Note stored for {signal_id[:8]}."

    def _account(self, given: list[str]) -> str:
        names = [a.name for a in self._config.accounts]
        if given:
            return given[0]
        if len(names) == 1:
            return names[0]
        raise UsageError(f"say which account: {', '.join(names)}")

    # -- switches and settings -----------------------------------------------------------

    def _cmd_toggle(self, args: list[str], at: datetime) -> str:
        if len(args) not in (2, 3) or args[1].lower() not in ("on", "off"):
            raise UsageError("/toggle <strategy> <on|off> [symbol]")
        on = args[1].lower() == "on"
        changed = self._settings.toggle(args[0], on, at, *args[2:])
        return f"{args[0]} is now {'on' if on else 'off'} for: {', '.join(changed)}."

    def _cmd_set(self, args: list[str], at: datetime) -> str:
        if len(args) not in (3, 4):
            raise UsageError("/set <strategy> <param> <value> [symbol] (lists as 1,2)")
        changed = self._settings.set_param(args[0], args[1], args[2], at, *args[3:])
        self._on_settings_changed()
        return (
            f"Stored {args[1]}={args[2]} for: {', '.join(changed)}. "
            "The engine is restarting with it."
        )

    def _cmd_pause(self, args: list[str], at: datetime) -> str:
        self.controller.pause(at)
        return "Paused: no new signals. Follow-ups continue. /resume to continue."

    def _cmd_resume(self, args: list[str], at: datetime) -> str:
        if self.controller.resume(at):
            return "Resumed."
        return "The pause is lifted, but the KILL SWITCH is still on. Lift it on the host."

    def _cmd_kill(self, args: list[str], at: datetime) -> str:
        self.controller.kill(at)
        return "Kill switch is on."


def _number(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise UsageError(f"not a number: {text}") from None
    if not value.is_finite():
        raise UsageError(f"not a number: {text}")
    return value
