"""Position sizing, shared by backtest and live signals.

Size is computed from the reference entry to the stop. The fill that actually happens may
differ; that difference is reported, never hidden by resizing afterwards.
"""

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum

from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import round_to_step


class SizingMode(StrEnum):
    RISK_PERCENT = "risk-percent"
    FIXED = "fixed"


@dataclass(frozen=True)
class SizingSettings:
    mode: SizingMode = SizingMode.RISK_PERCENT
    risk_percent: Decimal = Decimal(1)
    fixed_qty: Decimal | None = None
    max_leverage: Decimal = Decimal(3)  # cap on notional value as a multiple of equity

    def __post_init__(self) -> None:
        if self.mode is SizingMode.RISK_PERCENT and not 0 < self.risk_percent <= 100:
            raise ValueError("risk percent must be above 0 and at most 100")
        if self.mode is SizingMode.FIXED and (self.fixed_qty is None or self.fixed_qty <= 0):
            raise ValueError("fixed sizing needs a positive quantity")
        if self.max_leverage <= 0:
            raise ValueError("maximum leverage must be positive")


@dataclass(frozen=True)
class SizeResult:
    qty: Decimal
    capped: bool = False
    rejection: str | None = None


def position_size(
    entry: Decimal,
    stop: Decimal,
    equity: Decimal,
    instrument: Instrument,
    settings: SizingSettings,
) -> SizeResult:
    distance = abs(entry - stop)
    if entry <= 0 or distance == 0:
        raise ValueError("entry must be positive and differ from the stop")
    if equity <= 0:
        return SizeResult(Decimal(0), rejection="no-equity")
    if settings.mode is SizingMode.FIXED:
        assert settings.fixed_qty is not None
        wanted = settings.fixed_qty
    else:
        wanted = equity * settings.risk_percent / 100 / distance
    limit = equity * settings.max_leverage / entry
    capped = wanted > limit
    qty = round_to_step(min(wanted, limit), instrument.qty_step, ROUND_FLOOR)
    if qty <= 0 or qty < instrument.min_qty:
        return SizeResult(Decimal(0), capped, "below-min-quantity")
    if qty * entry < instrument.min_notional:
        return SizeResult(Decimal(0), capped, "below-min-notional")
    return SizeResult(qty, capped)
