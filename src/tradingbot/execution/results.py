"""What the automatic orders did, per signal. Never mixed with the user's reports."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from tradingbot.execution.models import WORKING, Order, Role
from tradingbot.risk.ledger import ZERO


@dataclass(frozen=True)
class ExecutionResult:
    venue: str
    state: str  # pending | open | closed | not-filled
    qty: Decimal = ZERO
    pnl: Decimal | None = None  # closed positions only, after estimated fees


def results(orders: Iterable[Order], fee_rate: Decimal) -> dict[str, ExecutionResult]:
    grouped: dict[str, list[Order]] = {}
    for order in orders:
        grouped.setdefault(order.signal_id, []).append(order)
    return {signal_id: _result(found, fee_rate) for signal_id, found in grouped.items()}


def _result(orders: list[Order], fee_rate: Decimal) -> ExecutionResult:
    entry = next(o for o in orders if o.role is Role.ENTRY)
    qty = entry.filled_qty
    if qty <= 0 or entry.avg_price is None:
        state = "pending" if entry.status in WORKING else "not-filled"
        return ExecutionResult(entry.venue, state)
    exits = [o for o in orders if o.role is not Role.ENTRY and o.avg_price is not None]
    if sum((o.filled_qty for o in exits), ZERO) < qty:
        return ExecutionResult(entry.venue, "open", qty)
    sign = 1 if entry.side == "buy" else -1
    pnl = sum(
        (
            (o.avg_price - entry.avg_price) * sign * o.filled_qty
            - fee_rate * (o.avg_price + entry.avg_price) * o.filled_qty
            for o in exits
        ),
        ZERO,
    )
    return ExecutionResult(entry.venue, "closed", qty, pnl)
