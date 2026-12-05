"""Prop-firm style rules for one account. Pure functions: time and prices are passed in.

Marks are candle closes, so a peak or a breach that happens only inside a candle is not
seen. A firm measuring on every tick can disagree with these numbers.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import ROUND_FLOOR, Decimal

from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import round_to_step
from tradingbot.risk.config import AccountConfig, DrawdownMode
from tradingbot.risk.ledger import ZERO, Exit, Trade
from tradingbot.risk.sizing import position_size
from tradingbot.signals.models import Signal

DAILY = "daily-loss-limit"
DRAWDOWN = "max-drawdown"

Marks = Mapping[str, Decimal]  # symbol -> latest close


@dataclass(frozen=True)
class Lock:
    day: date
    at: datetime
    confirmed: bool  # false: the breach depended on assumptions about unreported trades


@dataclass(frozen=True)
class AccountState:
    account: str
    day: date | None = None
    peak: Decimal = ZERO  # highest confirmed equity, for trailing drawdown
    day_start_unrealised: Mapping[str, Decimal] = field(default_factory=dict)  # by signal id
    daily_lock: Lock | None = None
    drawdown_lock: Lock | None = None
    reset_at: datetime | None = None  # trades created before this are ignored


@dataclass(frozen=True)
class Snapshot:
    account: str
    day: date
    balance: Decimal  # initial balance plus results, assumed losses included
    equity: Decimal  # balance plus unrealised
    confirmed_equity: Decimal  # from reported trades only
    day_pnl: Decimal
    confirmed_day_pnl: Decimal
    daily_limit: Decimal | None
    drawdown_floor: Decimal | None
    drawdown_reference: Decimal  # the level the drawdown is measured from
    open_risk: Decimal
    trades_today: int
    total_profit: Decimal
    best_day_profit: Decimal
    trading_days: int


@dataclass(frozen=True)
class Notice:
    key: str  # equal keys describe the same event, so it is announced once
    message: str


@dataclass(frozen=True)
class Decision:
    account: str
    qty: Decimal
    blocks: tuple[str, ...] = ()
    capped: bool = False

    @property
    def allowed(self) -> bool:
        return not self.blocks


def money(value: Decimal) -> str:
    return f"{value:,.2f}"


def new_state(config: AccountConfig) -> AccountState:
    return AccountState(config.name, peak=config.initial_balance)


def current_trades(state: AccountState, trades: Sequence[Trade]) -> list[Trade]:
    if state.reset_at is None:
        return list(trades)
    return [t for t in trades if t.created_at >= state.reset_at]


def _unrealised(trades: Sequence[Trade], marks: Marks) -> dict[str, Decimal]:
    return {t.signal.id: t.unrealised(marks.get(t.signal.series.symbol)) for t in trades}


def snapshot(
    config: AccountConfig,
    state: AccountState,
    trades: Sequence[Trade],
    marks: Marks,
    now: datetime,
) -> Snapshot:
    trades = current_trades(state, trades)
    day = config.trading_day(now)
    fee = config.fee_rate
    results: list[Exit] = [e for t in trades for e in t.results(fee)]
    reported: list[Exit] = [e for t in trades for e in t.exits if t.counts]
    unrealised = _unrealised(trades, marks)
    confirmed_ids = {t.signal.id for t in trades if t.confirmed}

    balance = config.initial_balance + sum((e.pnl for e in results), ZERO)
    equity = balance + sum(unrealised.values(), ZERO)
    confirmed_equity = (
        config.initial_balance
        + sum((e.pnl for e in reported), ZERO)
        + sum((v for key, v in unrealised.items() if key in confirmed_ids), ZERO)
    )

    start = state.day_start_unrealised if state.day == day else unrealised

    def today(exits: Sequence[Exit], keys: set[str]) -> Decimal:
        realised = sum((e.pnl for e in exits if config.trading_day(e.at) == day), ZERO)
        change = sum((unrealised[k] - start.get(k, ZERO) for k in keys), ZERO)
        return realised + change

    by_day: dict[date, Decimal] = {}
    for result in results:
        key = config.trading_day(result.at)
        by_day[key] = by_day.get(key, ZERO) + result.pnl

    reference, floor = config.initial_balance, None
    if config.max_drawdown is not None:
        limit = config.amount(config.max_drawdown.limit_percent)
        if config.max_drawdown.mode is not DrawdownMode.STATIC:
            reference = max(state.peak, config.initial_balance)
            if config.max_drawdown.lock_at_initial:
                reference = min(reference, config.initial_balance + limit)
        floor = reference - limit

    return Snapshot(
        account=config.name,
        day=day,
        balance=balance,
        equity=equity,
        confirmed_equity=confirmed_equity,
        day_pnl=today(results, set(unrealised)),
        confirmed_day_pnl=today(reported, confirmed_ids),
        daily_limit=(
            None
            if config.daily_loss_limit_percent is None
            else config.amount(config.daily_loss_limit_percent)
        ),
        drawdown_floor=floor,
        drawdown_reference=reference,
        open_risk=sum((t.open_risk(marks.get(t.signal.series.symbol), fee) for t in trades), ZERO),
        trades_today=sum(1 for t in trades if t.counts and config.trading_day(t.created_at) == day),
        total_profit=balance - config.initial_balance,
        best_day_profit=max([ZERO, *by_day.values()]),
        trading_days=len({config.trading_day(t.filled_at) for t in trades if t.filled_at}),
    )


def roll(
    config: AccountConfig,
    state: AccountState,
    trades: Sequence[Trade],
    marks: Marks,
    now: datetime,
) -> AccountState:
    """Start a new trading day if ``now`` is in one. Call before applying new data."""
    day = config.trading_day(now)
    if state.day is not None and day <= state.day:
        return state
    peak = state.peak
    drawdown = config.max_drawdown
    if state.day is not None and drawdown and drawdown.mode is DrawdownMode.TRAILING_EOD:
        peak = max(peak, snapshot(config, state, trades, marks, now).confirmed_equity)
    start = _unrealised(current_trades(state, trades), marks)
    return replace(
        state,
        day=day,
        peak=peak,
        day_start_unrealised={k: v for k, v in start.items() if v},
        daily_lock=None,
    )


def forget_assumed_locks(state: AccountState) -> AccountState:
    """After a report from the user, locks that rested on assumptions are judged again."""
    daily, drawdown = state.daily_lock, state.drawdown_lock
    return replace(
        state,
        daily_lock=daily if daily is None or daily.confirmed else None,
        drawdown_lock=drawdown if drawdown is None or drawdown.confirmed else None,
    )


def evaluate(
    config: AccountConfig,
    state: AccountState,
    trades: Sequence[Trade],
    marks: Marks,
    now: datetime,
) -> tuple[AccountState, Snapshot, list[Notice]]:
    """Apply the limits to the current picture: raise the peak, warn, lock."""
    state = roll(config, state, trades, marks, now)
    view = snapshot(config, state, trades, marks, now)
    drawdown = config.max_drawdown
    intraday = drawdown is not None and drawdown.mode is DrawdownMode.TRAILING_INTRADAY
    if intraday and view.confirmed_equity > state.peak:
        state = replace(state, peak=view.confirmed_equity)
        view = snapshot(config, state, trades, marks, now)

    notices: list[Notice] = []
    warn = config.warn_at_percent / 100
    name = config.name

    # Late data from an earlier day must not lock the current one.
    if view.daily_limit is not None and view.day == state.day:
        loss = -view.day_pnl
        if loss >= view.daily_limit:
            confirmed = -view.confirmed_day_pnl >= view.daily_limit
            if state.daily_lock is None:
                state = replace(state, daily_lock=Lock(view.day, now, confirmed))
                notices.append(
                    Notice(
                        f"limit:{name}:daily:{view.day}:{now.isoformat()}",
                        f"[{name}] DAILY LOSS LIMIT HIT: {money(loss)} of "
                        f"{money(view.daily_limit)}{_assumed(confirmed)}. New signals are "
                        "blocked until the next trading day.",
                    )
                )
            elif confirmed and not state.daily_lock.confirmed:
                state = replace(state, daily_lock=replace(state.daily_lock, confirmed=True))
        elif loss >= view.daily_limit * warn:
            notices.append(
                Notice(
                    f"warn:{name}:daily:{view.day}",
                    f"[{name}] Warning: daily loss {money(loss)} is close to the limit "
                    f"{money(view.daily_limit)}.",
                )
            )

    if view.drawdown_floor is not None:
        used = view.drawdown_reference - view.equity
        allowed = view.drawdown_reference - view.drawdown_floor
        since = state.reset_at.isoformat() if state.reset_at else "start"
        if view.equity <= view.drawdown_floor:
            confirmed = view.confirmed_equity <= view.drawdown_floor
            if state.drawdown_lock is None:
                state = replace(state, drawdown_lock=Lock(view.day, now, confirmed))
                notices.append(
                    Notice(
                        f"limit:{name}:drawdown:{since}:{now.isoformat()}",
                        f"[{name}] MAXIMUM DRAWDOWN HIT: equity {money(view.equity)} is at or "
                        f"below {money(view.drawdown_floor)}{_assumed(confirmed)}. New signals "
                        "stay blocked until the account is reset locally.",
                    )
                )
            elif confirmed and not state.drawdown_lock.confirmed:
                state = replace(state, drawdown_lock=replace(state.drawdown_lock, confirmed=True))
        elif used >= allowed * warn:
            notices.append(
                Notice(
                    f"warn:{name}:drawdown:{since}:{view.day}",
                    f"[{name}] Warning: equity {money(view.equity)} is close to the drawdown "
                    f"floor {money(view.drawdown_floor)}.",
                )
            )

    limit = config.max_trades_per_day
    if limit is not None and limit * warn <= view.trades_today < limit:
        notices.append(
            Notice(
                f"warn:{name}:trades:{view.day}",
                f"[{name}] Warning: {view.trades_today} of {limit} trades used today.",
            )
        )
    share = consistency_share(view)
    cap = config.consistency_max_day_percent
    if share is not None and cap is not None and share >= cap * warn:
        state_word = "breaks" if share > cap else "is close to"
        notices.append(
            Notice(
                f"warn:{name}:consistency:{view.day}:{state_word}",
                f"[{name}] Warning: the best day is {share:.0f}% of total profit, which "
                f"{state_word} the consistency rule of {cap}%.",
            )
        )
    return state, view, notices


def _assumed(confirmed: bool) -> str:
    return "" if confirmed else " (includes assumptions about unreported trades)"


def consistency_share(view: Snapshot) -> Decimal | None:
    """The best day as a percentage of total profit, if there is a profit."""
    if view.total_profit <= 0:
        return None
    return view.best_day_profit / view.total_profit * 100


@dataclass(frozen=True)
class Payout:
    profit: Decimal
    target: Decimal | None
    trading_days: int
    min_trading_days: int
    consistency_ok: bool

    @property
    def eligible(self) -> bool:
        return (
            self.target is not None
            and self.profit >= self.target
            and self.trading_days >= self.min_trading_days
            and self.consistency_ok
        )


def payout(config: AccountConfig, view: Snapshot) -> Payout:
    cap = config.consistency_max_day_percent
    share = consistency_share(view)
    target = config.profit_target_percent
    return Payout(
        view.total_profit,
        None if target is None else config.amount(target),
        view.trading_days,
        config.min_trading_days,
        cap is None or share is None or share <= cap,
    )


def assess(
    config: AccountConfig,
    state: AccountState,
    view: Snapshot,
    signal: Signal,
    instrument: Instrument,
    now: datetime,
) -> Decision:
    """May this account take the signal, and with what size? ``view`` must be current."""
    blocks = []
    if state.drawdown_lock:
        blocks.append(DRAWDOWN)
    if state.daily_lock:
        blocks.append(DAILY)
    if config.trading_hours and not config.trading_hours.contains(now):
        blocks.append("outside-trading-hours")
    if config.max_trades_per_day and view.trades_today >= config.max_trades_per_day:
        blocks.append("max-trades-per-day")
    if blocks:
        return Decision(config.name, ZERO, tuple(blocks))

    size = position_size(
        signal.entry, signal.stop, view.equity, instrument, config.sizing.settings()
    )
    if size.rejection:
        return Decision(config.name, ZERO, (size.rejection,))
    qty, capped = size.qty, size.capped
    if config.max_position_notional is not None:
        largest = round_to_step(
            config.max_position_notional / signal.entry, instrument.qty_step, ROUND_FLOOR
        )
        if qty > largest:
            qty, capped = largest, True
        if qty <= 0 or qty < instrument.min_qty or qty * signal.entry < instrument.min_notional:
            return Decision(config.name, ZERO, ("max-position-size",))

    # The new trade must fit even if it and every open trade are stopped.
    fees = (signal.entry + signal.stop) * qty * config.fee_rate
    risk = view.open_risk + abs(signal.entry - signal.stop) * qty + fees
    if view.daily_limit is not None and -view.day_pnl + risk > view.daily_limit:
        blocks.append("would-breach-daily-loss")
    if view.drawdown_floor is not None and view.equity - risk <= view.drawdown_floor:
        blocks.append("would-breach-max-drawdown")
    return Decision(config.name, qty if not blocks else ZERO, tuple(blocks), capped)
