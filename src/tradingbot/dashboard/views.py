"""What the dashboard shows, computed from the database. No user interface code here.

Two things are always kept apart: **reported results** come from the user's own fills and
exits, **market outcomes** only say what the price did after a signal.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from tradingbot.app.config import AppConfig
from tradingbot.app.control import Controller
from tradingbot.journal.records import Record, records
from tradingbot.persistence.store import Store
from tradingbot.risk.config import AccountConfig
from tradingbot.risk.ledger import ZERO
from tradingbot.risk.tracker import DAILY, DRAWDOWN, consistency_share, current_trades
from tradingbot.signals.models import Signal, SignalStatus

OPEN_STATUSES = ("unreported", "open")
CLOSED_STATUSES = ("closed", "skipped", "not-taken")


@dataclass(frozen=True)
class Rule:
    name: str
    current: str
    limit: str
    state: str  # ok | warning | blocked | info


@dataclass(frozen=True)
class AccountView:
    name: str
    balance: Decimal
    equity: Decimal
    day_pnl: Decimal
    open_risk: Decimal
    locks: tuple[str, ...]
    rules: tuple[Rule, ...]


@dataclass(frozen=True)
class EquityPoint:
    at: datetime
    reported: Decimal  # initial balance plus reported results
    with_assumed: Decimal  # and the losses assumed for unreported stops


@dataclass(frozen=True)
class Reported:
    strategy: str
    symbol: str
    timeframe: str
    closed: int
    wins: int
    losses: int
    pnl: Decimal
    average_r: Decimal | None
    assumed_pnl: Decimal


@dataclass(frozen=True)
class Market:
    strategy: str
    symbol: str
    timeframe: str
    signals: int
    targets: int
    stops: int
    expired: int
    active: int


def journal_rows(store: Store, config: AppConfig) -> list[Record]:
    with store.transaction() as tx:
        return records(tx, config.accounts)


def todays(rows: Sequence[Record], now: datetime) -> list[Record]:
    """Everything raised or held back since midnight UTC, newest first."""
    day = now.astimezone(UTC).date()
    return sorted(
        (r for r in rows if r.time.astimezone(UTC).date() == day),
        key=lambda r: r.time,
        reverse=True,
    )


def account_view(store: Store, config: AccountConfig, now: datetime) -> AccountView:
    view, progress, locks = Controller(store, [config]).status(config.name, now)
    warn = config.warn_at_percent / 100
    rules: list[Rule] = []

    def level(used: Decimal, limit: Decimal, locked: bool = False) -> str:
        if locked or used >= limit:
            return "blocked"
        return "warning" if used >= limit * warn else "ok"

    if view.daily_limit is not None:
        loss = max(-view.day_pnl, ZERO)
        rules.append(
            Rule(
                "Daily loss",
                f"{loss:,.2f}",
                f"{view.daily_limit:,.2f}",
                level(loss, view.daily_limit, DAILY in locks),
            )
        )
    if view.drawdown_floor is not None:
        used = max(view.drawdown_reference - view.equity, ZERO)
        allowed = view.drawdown_reference - view.drawdown_floor
        assert config.max_drawdown is not None
        rules.append(
            Rule(
                f"Drawdown ({config.max_drawdown.mode.value})",
                f"equity {view.equity:,.2f}",
                f"floor {view.drawdown_floor:,.2f}",
                level(used, allowed, DRAWDOWN in locks),
            )
        )
    if config.max_trades_per_day is not None:
        used, limit = Decimal(view.trades_today), Decimal(config.max_trades_per_day)
        rules.append(Rule("Trades today", f"{used}", f"{limit}", level(used, limit)))
    if config.max_position_notional is not None:
        cap = f"{config.max_position_notional:,.0f} USDT"
        rules.append(Rule("Position size", "applied to each signal", cap, "info"))
    if config.trading_hours is not None:
        hours = config.trading_hours
        inside = hours.contains(now)
        rules.append(
            Rule(
                "Trading hours",
                "open" if inside else "closed",
                f"{', '.join(hours.windows)} {hours.timezone}, {' '.join(hours.days)}",
                "ok" if inside else "blocked",
            )
        )
    if config.consistency_max_day_percent is not None:
        share, cap = consistency_share(view), config.consistency_max_day_percent
        if share is None:
            rules.append(Rule("Consistency", "no profit yet", f"{cap}%", "info"))
        else:
            state = "warning" if share >= cap * warn else "ok"
            rules.append(Rule("Consistency", f"best day {share:.0f}%", f"{cap}%", state))
    if progress.target is not None:
        rules.append(
            Rule(
                "Payout progress",
                f"profit {progress.profit:,.2f}, {progress.trading_days} trading days",
                f"{progress.target:,.2f}, {progress.min_trading_days} days"
                + ("" if progress.consistency_ok else ", consistency not met"),
                "ok" if progress.eligible else "info",
            )
        )
    return AccountView(
        config.name,
        view.balance,
        view.equity,
        view.day_pnl,
        view.open_risk,
        tuple(locks),
        tuple(rules),
    )


def equity_curve(store: Store, config: AccountConfig) -> list[EquityPoint]:
    """Realised balance after each result, since the last account reset."""
    with store.transaction() as tx:
        state = tx.account_state(config.name)
        trades = tx.trades(account=config.name)
    if state is not None:
        trades = current_trades(state, trades)
    changes: list[tuple[datetime, Decimal, Decimal]] = []
    for trade in trades:
        if not trade.counts:
            continue
        changes += [(e.at, e.pnl, e.pnl) for e in trade.exits]
        assumed = trade.assumed_loss(config.fee_rate)
        if assumed:
            changes.append((assumed.at, ZERO, assumed.pnl))
    reported = both = config.initial_balance
    changes.sort()
    # The curve starts at the initial balance, just before the first result.
    points = [EquityPoint(changes[0][0] - timedelta(minutes=1), reported, both)] if changes else []
    for at, from_report, total in changes:
        reported += from_report
        both += total
        points.append(EquityPoint(at, reported, both))
    return points


def reported_performance(rows: Sequence[Record]) -> list[Reported]:
    groups: dict[tuple[str, str, str], list[Record]] = {}
    for row in rows:
        if row.pnl is not None or row.assumed_pnl is not None:
            groups.setdefault((row.strategy, row.symbol, row.timeframe), []).append(row)
    result = []
    for key, group in sorted(groups.items()):
        closed = [r for r in group if r.status == "closed" and r.pnl is not None]
        multiples = [r.r_multiple for r in closed if r.r_multiple is not None]
        average = None
        if multiples:
            average = (sum(multiples, ZERO) / len(multiples)).quantize(Decimal("0.001"))
        result.append(
            Reported(
                *key,
                closed=len(closed),
                wins=sum(1 for r in closed if r.pnl > 0),
                losses=sum(1 for r in closed if r.pnl <= 0),
                pnl=sum((r.pnl for r in group if r.pnl is not None), ZERO),
                average_r=average,
                assumed_pnl=sum((r.assumed_pnl for r in group if r.assumed_pnl is not None), ZERO),
            )
        )
    return result


def market_outcomes(signals: Sequence[Signal]) -> list[Market]:
    """One count per signal, whatever any account did with it."""
    groups: dict[tuple[str, str, str], list[Signal]] = {}
    for item in signals:
        key = (item.strategy, item.series.symbol, item.series.timeframe.value)
        groups.setdefault(key, []).append(item)
    return [
        Market(
            *key,
            signals=len(group),
            targets=sum(1 for s in group if s.outcome == "targets"),
            stops=sum(1 for s in group if s.outcome == "stop"),
            expired=sum(1 for s in group if s.status is SignalStatus.EXPIRED),
            active=sum(1 for s in group if s.active),
        )
        for key, group in sorted(groups.items())
    ]
