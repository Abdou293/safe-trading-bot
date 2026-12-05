"""What an account holds, as far as the system can know it.

Orders are placed by hand, so the picture is built from the user's reports and, where a
report is missing, from pessimistic assumptions: a sent signal reserves its risk, a market
stop without a report counts as a loss, and an unreported target never counts as profit.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from tradingbot.signals.models import Signal

ZERO = Decimal(0)


def last_moment(close_time: datetime) -> datetime:
    """The latest instant that still belongs to a candle."""
    return close_time - timedelta(microseconds=1)


class TradeStatus(StrEnum):
    RESERVED = "reserved"  # signal sent, nothing reported yet
    FILLED = "filled"  # the user reported an entry
    CLOSED = "closed"  # the user reported the full exit
    SKIPPED = "skipped"  # the user reported not taking it
    RELEASED = "released"  # it could not have been taken


GONE = (TradeStatus.SKIPPED, TradeStatus.RELEASED)


@dataclass(frozen=True)
class Exit:
    qty: Decimal
    price: Decimal
    pnl: Decimal  # net of fees
    at: datetime


@dataclass(frozen=True)
class Trade:
    account: str
    signal: Signal
    planned_qty: Decimal
    created_at: datetime
    status: TradeStatus = TradeStatus.RESERVED
    fill_qty: Decimal | None = None
    fill_price: Decimal | None = None
    filled_at: datetime | None = None
    exits: tuple[Exit, ...] = ()

    @property
    def counts(self) -> bool:
        return self.status not in GONE

    @property
    def confirmed(self) -> bool:
        return self.status in (TradeStatus.FILLED, TradeStatus.CLOSED)

    @property
    def entry_basis(self) -> Decimal:
        return self.signal.entry if self.fill_price is None else self.fill_price

    @property
    def open_qty(self) -> Decimal:
        if not self.counts or self.status is TradeStatus.CLOSED:
            return ZERO
        total = self.planned_qty if self.fill_qty is None else self.fill_qty
        return total - sum((e.qty for e in self.exits), ZERO)

    def estimated_fees(self, price: Decimal, qty: Decimal, fee_rate: Decimal) -> Decimal:
        """Fees of both sides."""
        return (self.entry_basis + price) * qty * fee_rate

    def assumed_loss(self, fee_rate: Decimal) -> Exit | None:
        """The market reached the stop and the open quantity has no report."""
        qty = self.open_qty
        if qty <= 0 or self.signal.outcome != "stop":
            return None
        stop = self.signal.stop
        gross = (stop - self.entry_basis) * self.signal.direction.sign * qty
        pnl = min(gross, ZERO) - self.estimated_fees(stop, qty, fee_rate)
        assert self.signal.closed_at is not None
        return Exit(qty, stop, pnl, last_moment(self.signal.closed_at))

    def results(self, fee_rate: Decimal) -> tuple[Exit, ...]:
        """Reported exits plus any assumed loss."""
        if not self.counts:
            return ()
        assumed = self.assumed_loss(fee_rate)
        return (*self.exits, assumed) if assumed else self.exits

    def unrealised(self, mark: Decimal | None) -> Decimal:
        qty = self.open_qty
        if qty <= 0 or mark is None or self.signal.outcome == "stop":
            return ZERO
        value = (mark - self.entry_basis) * self.signal.direction.sign * qty
        if self.status is TradeStatus.RESERVED:
            # Unconfirmed: only losses count, and only once the market allowed an entry.
            return min(value, ZERO) if self.signal.status == "open" else ZERO
        if self.signal.outcome == "targets":
            return min(value, ZERO)  # profit waits for the user's report
        return value

    def open_risk(self, mark: Decimal | None, fee_rate: Decimal) -> Decimal:
        """Further loss, from the current equity, if the stop is hit now."""
        qty = self.open_qty
        if qty <= 0 or self.signal.outcome in ("stop", "targets"):
            return ZERO
        stop = self.signal.stop
        to_stop = (self.entry_basis - stop) * self.signal.direction.sign * qty
        remaining = max(to_stop + self.unrealised(mark), ZERO)
        return remaining + self.estimated_fees(stop, qty, fee_rate)
