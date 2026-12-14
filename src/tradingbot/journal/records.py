"""The trade journal: what was signalled, taken, skipped or held back, and why.

One row per account and signal, plus one row per idea that never became a signal.
Money columns come from the user's reports; assumed losses are shown separately.
"""

import csv
import io
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from decimal import Decimal

from tradingbot.execution.results import results
from tradingbot.persistence.store import Transaction
from tradingbot.risk.config import AccountConfig
from tradingbot.risk.ledger import ZERO, Trade, TradeStatus

TAKEN = {
    TradeStatus.RESERVED: "unreported",
    TradeStatus.FILLED: "open",
    TradeStatus.CLOSED: "closed",
    TradeStatus.SKIPPED: "skipped",
    TradeStatus.RELEASED: "not-taken",
}


@dataclass(frozen=True)
class Record:
    time: datetime  # close of the signal candle
    signal_id: str
    account: str
    strategy: str
    symbol: str
    timeframe: str
    direction: str
    status: str  # unreported | open | closed | skipped | not-taken | blocked | suppressed
    reason: str  # why the signal was raised, or why it was held back
    reference_entry: Decimal | None = None
    stop: Decimal | None = None
    targets: str = ""
    planned_qty: Decimal | None = None
    fill_qty: Decimal | None = None
    fill_price: Decimal | None = None
    exit_price: Decimal | None = None  # quantity-weighted
    pnl: Decimal | None = None  # reported, net of fees
    r_multiple: Decimal | None = None
    assumed_pnl: Decimal | None = None  # a market stop without a report
    market_outcome: str = ""
    notes: str = ""
    screenshots: str = ""
    # Automatic paper or testnet orders, kept apart from the reported columns above.
    execution_source: str = ""  # paper | testnet
    execution_state: str = ""  # pending | open | closed | not-filled
    execution_pnl: Decimal | None = None


def records(tx: Transaction, accounts: Sequence[AccountConfig]) -> list[Record]:
    fees: Mapping[str, Decimal] = {a.name: a.fee_rate for a in accounts}
    notes: dict[str, list[str]] = {}
    shots: dict[str, list[str]] = {}
    for item in tx.annotations():
        (notes if item.kind == "note" else shots).setdefault(item.signal_id, []).append(item.value)

    reasons = {(e.signal_id, e.account): e.reason for e in tx.journal("signal")}
    found = [
        _trade_record(
            trade,
            reasons.get((trade.signal.id, trade.account), trade.signal.reason),
            fees.get(trade.account, ZERO),
            " | ".join(notes.get(trade.signal.id, [])),
            " | ".join(shots.get(trade.signal.id, [])),
        )
        for trade in tx.trades()
    ]
    for action in ("blocked", "suppressed"):
        found += [
            Record(
                entry.at,
                entry.signal_id or "",
                entry.account or "",
                entry.strategy or "",
                entry.symbol,
                entry.timeframe or "",
                entry.direction or "",
                action,
                entry.reason,
                reference_entry=entry.entry,
                stop=entry.stop,
            )
            for entry in tx.journal(action)
        ]
    orders = tx.orders()
    done = {}
    for venue, account in {(o.venue, o.account) for o in orders}:
        own = [o for o in orders if (o.venue, o.account) == (venue, account)]
        for signal_id, result in results(own, fees.get(account, ZERO)).items():
            done[signal_id, account] = result
    found = [
        replace(
            r,
            execution_source=done[r.signal_id, r.account].venue,
            execution_state=done[r.signal_id, r.account].state,
            execution_pnl=done[r.signal_id, r.account].pnl,
        )
        if (r.signal_id, r.account) in done
        else r
        for r in found
    ]
    return sorted(found, key=lambda r: (r.time, r.signal_id, r.account))


def _trade_record(
    trade: Trade, reason: str, fee_rate: Decimal, notes: str, screenshots: str
) -> Record:
    signal = trade.signal
    exited = sum((e.qty for e in trade.exits), ZERO)
    pnl = exit_price = r_multiple = None
    if trade.exits and trade.counts:
        pnl = sum((e.pnl for e in trade.exits), ZERO)
        exit_price = sum((e.price * e.qty for e in trade.exits), ZERO) / exited
        risk = abs(signal.entry - signal.stop) * exited
        r_multiple = (pnl / risk).quantize(Decimal("0.001"))
    assumed = trade.assumed_loss(fee_rate) if trade.counts else None
    return Record(
        signal.candle_close_time,
        signal.id,
        trade.account,
        signal.strategy,
        signal.series.symbol,
        signal.series.timeframe.value,
        signal.direction.value,
        TAKEN[trade.status],
        reason,
        signal.entry,
        signal.stop,
        " ".join(f"{t:f}" for t in signal.targets),
        trade.planned_qty,
        trade.fill_qty,
        trade.fill_price,
        exit_price,
        pnl,
        r_multiple,
        assumed.pnl if assumed else None,
        signal.outcome or signal.status.value,
        notes,
        screenshots,
    )


def to_csv(rows: Sequence[Record]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, [f.name for f in fields(Record)], lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _cell(value) for key, value in asdict(row).items()})
    return buffer.getvalue()


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return f"{value:f}"
    if isinstance(value, datetime):
        return value.isoformat()
    text = str(value)
    # A spreadsheet must show user text, never run it as a formula.
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text
