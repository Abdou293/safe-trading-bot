"""What a strategy proposes. Position size is deliberately absent: risk decides it."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Direction(StrEnum):
    LONG = "long"
    SHORT = "short"

    @property
    def sign(self) -> int:
        return 1 if self is Direction.LONG else -1


@dataclass(frozen=True, slots=True)
class TradeIdea:
    direction: Direction
    entry: Decimal  # reference entry: close of the signal candle
    stop: Decimal
    targets: tuple[Decimal, ...]
    valid_for_bars: int
    reason: str

    def __post_init__(self) -> None:
        sign = self.direction.sign
        if min(self.entry, self.stop, *self.targets) <= 0:
            raise ValueError("prices must be positive")
        if (self.entry - self.stop) * sign <= 0:
            raise ValueError("stop must be on the losing side of the entry")
        if not self.targets:
            raise ValueError("at least one target is required")
        if any((target - self.entry) * sign <= 0 for target in self.targets):
            raise ValueError("targets must be on the winning side of the entry")
        if self.valid_for_bars < 1:
            raise ValueError("valid_for_bars must be at least 1")
