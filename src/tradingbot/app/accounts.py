"""Applies the risk rules to the stored accounts."""

from datetime import datetime

from tradingbot.persistence.store import Transaction
from tradingbot.risk.config import AccountConfig
from tradingbot.risk.tracker import AccountState, Snapshot, evaluate, new_state, roll
from tradingbot.signals.outbox import MessageKind

KILLED = "killed"
PAUSED = "paused"


def load_state(tx: Transaction, config: AccountConfig) -> AccountState:
    return tx.account_state(config.name) or new_state(config)


def start_day(tx: Transaction, config: AccountConfig, now: datetime) -> None:
    """Roll the trading day on the picture as it was before new data is applied."""
    state = load_state(tx, config)
    rolled = roll(config, state, tx.trades(account=config.name), tx.marks(), now)
    tx.save_account_state(rolled)


def judge(tx: Transaction, config: AccountConfig, now: datetime) -> tuple[AccountState, Snapshot]:
    """Evaluate one account, store the result and queue its warnings."""
    state, view, notices = evaluate(
        config, load_state(tx, config), tx.trades(account=config.name), tx.marks(), now
    )
    tx.save_account_state(state)
    if not tx.flag(KILLED):
        for notice in notices:
            tx.enqueue(notice.key, MessageKind.RISK, notice.message, now)
    return state, view
