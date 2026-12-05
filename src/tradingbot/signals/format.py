"""Plain-text messages. No message promises or implies a profit."""

from collections.abc import Sequence
from datetime import datetime

from tradingbot.risk.tracker import Decision
from tradingbot.signals.models import Signal
from tradingbot.signals.tracker import FollowUp, FollowUpKind

DISCLAIMER = "Not financial advice. Trading can lose money."

EXPIRY_REASONS = {
    "price-past-stop": "price was already past the stop",
    "price-past-target": "price was already past the first target",
    "no-data": "no market data inside the entry window",
}


def _when(moment: datetime) -> str:
    return f"{moment:%Y-%m-%d %H:%M} UTC"


def signal_message(signal: Signal, decisions: Sequence[Decision]) -> str:
    targets = ", ".join(f"{target:f}" for target in signal.targets)
    lines = [
        f"SIGNAL {signal.id}",
        f"{signal.direction.value.upper()} {signal.series} ({signal.strategy})",
        f"Entry (reference): {signal.entry:f}",
        f"Stop: {signal.stop:f}",
        f"Targets: {targets}",
        f"Candle closed: {_when(signal.candle_close_time)}",
        f"Entry valid until: {_when(signal.valid_until)}",
        f"Why: {signal.reason}",
    ]
    for decision in decisions:
        if decision.allowed:
            note = " (reduced by a size cap)" if decision.capped else ""
            lines.append(f"[{decision.account}] size: {decision.qty:f}{note}")
        else:
            lines.append(f"[{decision.account}] BLOCKED: {', '.join(decision.blocks)}")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def follow_up_message(signal: Signal, follow_up: FollowUp, delayed: bool) -> str:
    head = f"SIGNAL {signal.id} {signal.direction.value.upper()} {signal.series}"
    if follow_up.kind is FollowUpKind.STOP:
        text = f"stop {follow_up.price:f} reached in the market"
    elif follow_up.kind is FollowUpKind.TARGET:
        done = " (last target)" if follow_up.final else ""
        text = f"target {follow_up.number} at {follow_up.price:f} reached in the market{done}"
    else:
        text = f"expired: {EXPIRY_REASONS.get(follow_up.reason, follow_up.reason)}"
    late = " [delayed: found after an interruption]" if delayed else ""
    return f"{head}\n{text}, candle closed {_when(follow_up.at)}{late}"
