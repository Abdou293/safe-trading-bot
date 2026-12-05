"""Tradable instrument and its exchange precision rules."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    tick_size: Decimal
    qty_step: Decimal
    min_qty: Decimal
    min_notional: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if min(self.tick_size, self.qty_step) <= 0:
            raise ValueError(f"{self.symbol}: tick size and quantity step must be positive")
        if min(self.min_qty, self.min_notional) < 0:
            raise ValueError(f"{self.symbol}: minimum sizes cannot be negative")
