"""Actions of the user: reporting trades, pausing, the kill switch.

Telegram commands will call this in a later phase. ``unkill`` and ``reset_account`` are
meant to be reachable only from the local command line.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from tradingbot.app.accounts import KILLED, PAUSED, judge, load_state, start_day
from tradingbot.persistence.store import JournalEntry, Store, Transaction
from tradingbot.risk.config import AccountConfig
from tradingbot.risk.ledger import Exit, Trade, TradeStatus
from tradingbot.risk.tracker import (
    DAILY,
    DRAWDOWN,
    Payout,
    Snapshot,
    forget_assumed_locks,
    new_state,
    payout,
    roll,
    snapshot,
)
from tradingbot.signals.outbox import MessageKind, MessageStatus


class ReportError(ValueError):
    """The report does not fit what is stored."""


class Controller:
    def __init__(self, store: Store, accounts: Sequence[AccountConfig]) -> None:
        self._store = store
        self._accounts = {account.name: account for account in accounts}

    # -- reports -------------------------------------------------------------------------

    def report_fill(
        self, account: str, signal_id: str, qty: Decimal, price: Decimal, at: datetime
    ) -> None:
        if qty <= 0 or price <= 0:
            raise ReportError("quantity and price must be positive")

        def change(tx: Transaction, trade: Trade) -> str:
            if trade.exits:
                raise ReportError("exits were already reported for this trade")
            tx.save_trade(
                replace(
                    trade, status=TradeStatus.FILLED, fill_qty=qty, fill_price=price, filled_at=at
                )
            )
            return f"filled {qty:f} at {price:f}"

        self._report(account, signal_id, at, change)

    def report_exit(
        self,
        account: str,
        signal_id: str,
        price: Decimal,
        at: datetime,
        *,
        qty: Decimal | None = None,
        fee: Decimal | None = None,
    ) -> None:
        """``qty`` defaults to everything open; ``fee`` (both sides) to an estimate."""
        config = self._config(account)
        if price <= 0 or (fee is not None and fee < 0):
            raise ReportError("price must be positive and the fee not negative")

        def change(tx: Transaction, trade: Trade) -> str:
            if trade.status is not TradeStatus.FILLED:
                raise ReportError("report the fill before the exit")
            amount = trade.open_qty if qty is None else qty
            if not 0 < amount <= trade.open_qty:
                raise ReportError(f"exit quantity must be above 0 and at most {trade.open_qty:f}")
            cost = trade.estimated_fees(price, amount, config.fee_rate) if fee is None else fee
            pnl = (price - trade.entry_basis) * trade.signal.direction.sign * amount - cost
            tx.add_exit(account, signal_id, Exit(amount, price, pnl, at))
            if amount == trade.open_qty:
                tx.save_trade(replace(trade, status=TradeStatus.CLOSED))
            return f"exited {amount:f} at {price:f}, result {pnl:.2f}"

        self._report(account, signal_id, at, change)

    def report_skip(self, account: str, signal_id: str, at: datetime) -> None:
        def change(tx: Transaction, trade: Trade) -> str:
            if trade.exits:
                raise ReportError("exits were already reported for this trade")
            tx.save_trade(
                replace(
                    trade,
                    status=TradeStatus.SKIPPED,
                    fill_qty=None,
                    fill_price=None,
                    filled_at=None,
                )
            )
            return "skipped"

        self._report(account, signal_id, at, change)

    def _report(
        self,
        account: str,
        signal_id: str,
        at: datetime,
        change: Callable[[Transaction, Trade], str],
    ) -> None:
        config = self._config(account)
        with self._store.transaction() as tx:
            trade = tx.trade(account, signal_id)
            if trade is None:
                raise ReportError(f"no signal {signal_id} for account {account}")
            start_day(tx, config, at)
            before = load_state(tx, config)
            text = change(tx, trade)
            tx.record(
                JournalEntry(
                    f"report:{account}:{signal_id}:{at.isoformat()}:{text}",
                    at,
                    "report",
                    text,
                    trade.signal.series.symbol,
                    signal_id=signal_id,
                    account=account,
                    strategy=trade.signal.strategy,
                )
            )
            tx.save_account_state(forget_assumed_locks(before))
            after, _ = judge(tx, config, at)
            for rule, was, now in (
                (DAILY, before.daily_lock, after.daily_lock),
                (DRAWDOWN, before.drawdown_lock, after.drawdown_lock),
            ):
                if was and not now:
                    tx.enqueue(
                        f"unlocked:{account}:{rule}:{at.isoformat()}",
                        MessageKind.RISK,
                        f"[{account}] After your report, {rule} is no longer reached.",
                        at,
                    )

    def skip_all(self, signal_id: str, at: datetime) -> list[str]:
        """Skip a signal for every account that has reported nothing on it."""
        with self._store.transaction() as tx:
            waiting = [
                trade.account
                for trade in tx.trades(signal_id=signal_id)
                if trade.status is TradeStatus.RESERVED and trade.account in self._accounts
            ]
        for account in waiting:
            self.report_skip(account, signal_id, at)
        return waiting

    def find_signal(self, prefix: str) -> str:
        """The one signal whose ID starts with ``prefix`` (at least four characters)."""
        prefix = prefix.lower()
        if len(prefix) < 4:
            raise ReportError("give at least 4 characters of the signal ID")
        with self._store.transaction() as tx:
            found = tx.signal_ids(prefix)
        if not found:
            raise ReportError(f"no signal starts with {prefix}")
        if len(found) > 1:
            raise ReportError(f"{prefix} matches several signals: {', '.join(found)}")
        return found[0]

    def add_note(self, signal_id: str, text: str, at: datetime) -> None:
        self._annotate(signal_id, "note", text.strip(), at)

    def add_screenshot(self, signal_id: str, path: str, at: datetime) -> None:
        self._annotate(signal_id, "screenshot", path, at)

    def _annotate(self, signal_id: str, kind: str, value: str, at: datetime) -> None:
        if not value:
            raise ReportError("nothing to attach")
        with self._store.transaction() as tx:
            if tx.signal(signal_id) is None:
                raise ReportError(f"no signal {signal_id}")
            tx.annotate(signal_id, kind, value, at)

    # -- status --------------------------------------------------------------------------

    def status(self, account: str, now: datetime) -> tuple[Snapshot, Payout, list[str]]:
        """The current picture of an account, without changing anything."""
        config = self._config(account)
        with self._store.transaction() as tx:
            trades = tx.trades(account=account)
            marks = tx.marks()
            state = roll(config, load_state(tx, config), trades, marks, now)
            view = snapshot(config, state, trades, marks, now)
        locks = [
            rule
            for rule, lock in ((DAILY, state.daily_lock), (DRAWDOWN, state.drawdown_lock))
            if lock
        ]
        return view, payout(config, view), locks

    def paused(self) -> bool:
        with self._store.transaction() as tx:
            return tx.flag(PAUSED)

    def killed(self) -> bool:
        with self._store.transaction() as tx:
            return tx.flag(KILLED)

    # -- switches ------------------------------------------------------------------------

    def pause(self, at: datetime) -> None:
        with self._store.transaction() as tx:
            tx.set_flag(PAUSED, True, at)
            _log(tx, at, "paused")

    def resume(self, at: datetime) -> bool:
        """Lift a pause. Returns ``False`` if the kill switch still blocks signals."""
        with self._store.transaction() as tx:
            tx.set_flag(PAUSED, False, at)
            _log(tx, at, "resumed")
            return not tx.flag(KILLED)

    def kill(self, at: datetime) -> None:
        with self._store.transaction() as tx:
            if tx.flag(KILLED):
                return
            tx.set_flag(KILLED, True, at)
            for message in tx.messages(MessageStatus.PENDING):
                if message.kind in (MessageKind.SIGNAL, MessageKind.FOLLOW_UP, MessageKind.RISK):
                    tx.set_message_status(message.key, MessageStatus.CANCELLED, at)
                    if message.kind is MessageKind.SIGNAL and message.signal_id:
                        tx.release_reservations(message.signal_id)
            _log(tx, at, "kill switch on")
            tx.enqueue(
                f"killed:{at.isoformat()}",
                MessageKind.CONTROL,
                "KILL SWITCH ON: no new signals and no follow-ups. Open positions are not "
                "touched, manage them yourself. Automatic paper/testnet entries still waiting are "
                "cancelled; their protective stops stay. Only a local command on the host "
                "undoes this.",
                at,
            )

    def unkill(self, at: datetime) -> None:
        with self._store.transaction() as tx:
            tx.set_flag(KILLED, False, at)
            _log(tx, at, "kill switch off")

    def reset_account(self, account: str, at: datetime) -> None:
        """Start the account over, e.g. a new evaluation. Earlier trades stay stored."""
        config = self._config(account)
        with self._store.transaction() as tx:
            tx.save_account_state(replace(new_state(config), reset_at=at))
            _log(tx, at, "account reset", account)

    def _config(self, account: str) -> AccountConfig:
        try:
            return self._accounts[account]
        except KeyError:
            raise ReportError(f"unknown account: {account}") from None


def _log(tx: Transaction, at: datetime, text: str, account: str | None = None) -> None:
    key = f"control:{text}:{account}:{at.isoformat()}"
    tx.record(JournalEntry(key, at, "control", text, "-", account=account))
