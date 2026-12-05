"""Conservative price rules, shared by the backtester and live signal tracking."""

from decimal import Decimal

from tradingbot.domain.candle import Candle
from tradingbot.domain.ideas import Direction


def entry_block(open_: Decimal, direction: Direction, stop: Decimal, target: Decimal) -> str | None:
    """Why a market entry at this open must not be taken, or ``None``."""
    if (open_ - stop) * direction.sign <= 0:
        return "price-past-stop"
    if (open_ - target) * direction.sign >= 0:
        return "price-past-target"
    return None


def stop_reached(candle: Candle, direction: Direction, stop: Decimal) -> bool:
    worst = candle.low if direction is Direction.LONG else candle.high
    return (worst - stop) * direction.sign <= 0


def target_reached(candle: Candle, direction: Direction, target: Decimal, tick: Decimal) -> bool:
    """A target needs a trade at least one tick through it: a touch is not enough."""
    best = candle.high if direction is Direction.LONG else candle.low
    return (best - target) * direction.sign >= tick
