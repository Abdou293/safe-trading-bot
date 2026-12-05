"""Funding payments of perpetual contracts."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from tradingbot.domain.timeframe import EPOCH

FIXED_RATE = Decimal("0.0001")  # 0.01% per interval
FIXED_INTERVAL = timedelta(hours=8)


@dataclass(frozen=True)
class FundingSchedule:
    times: tuple[datetime, ...] = ()
    rates: tuple[Decimal, ...] = ()
    always_cost: bool = False  # True: charged to both directions (fallback assumption)

    def __post_init__(self) -> None:
        if len(self.times) != len(self.rates):
            raise ValueError("each funding time needs a rate")
        if any(a >= b for a, b in zip(self.times, self.times[1:], strict=False)):
            raise ValueError("funding times must be strictly increasing")

    @classmethod
    def historical(cls, entries: Sequence[tuple[datetime, Decimal]]) -> "FundingSchedule":
        ordered = sorted(dict(entries).items())
        return cls(tuple(t for t, _ in ordered), tuple(r for _, r in ordered))

    @classmethod
    def fixed(cls, start: datetime, end: datetime, rate: Decimal = FIXED_RATE) -> "FundingSchedule":
        moment = start - (start - EPOCH) % FIXED_INTERVAL
        times = []
        while moment < end:
            times.append(moment)
            moment += FIXED_INTERVAL
        return cls(tuple(times), (rate,) * len(times), always_cost=True)

    def cost(self, index: int, direction_sign: int, notional: Decimal) -> Decimal:
        """Positive means the position pays. Longs pay a positive historical rate."""
        rate = self.rates[index]
        if self.always_cost:
            return abs(rate) * notional
        return direction_sign * rate * notional
