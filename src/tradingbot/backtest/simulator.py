"""Simulates manual execution of signals on finer-grained candles.

One run covers one strategy on one symbol with its own account. The simulator only
consumes what the engine emitted; it never feeds anything back into signal generation.
Fill rules are deliberately conservative.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from tradingbot.backtest.funding import FundingSchedule
from tradingbot.domain.candle import Candle
from tradingbot.domain.ideas import Direction
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import round_to_step
from tradingbot.engine.outputs import SignalCandidate
from tradingbot.risk.sizing import SizingSettings, position_size


@dataclass(frozen=True)
class CostModel:
    fee_rate: Decimal = Decimal("0.0005")  # taker, charged on every fill
    slippage: Decimal = Decimal("0.0002")  # market and stop orders


@dataclass(frozen=True)
class SimulationSettings:
    initial_balance: Decimal = Decimal(10_000)
    sizing: SizingSettings = field(default_factory=SizingSettings)
    costs: CostModel = field(default_factory=CostModel)
    latency: timedelta = timedelta(seconds=60)


@dataclass(frozen=True)
class Trade:
    strategy: str
    symbol: str
    direction: Direction
    decision_time: datetime
    entry_time: datetime
    exit_time: datetime
    reference_entry: Decimal
    entry_price: Decimal
    stop: Decimal
    qty: Decimal
    exit_price: Decimal  # quantity-weighted over all exits
    exit_reason: str  # target | stop | end-of-data
    gross_pnl: Decimal
    fees: Decimal
    funding: Decimal
    net_pnl: Decimal
    r_multiple: float  # net result relative to the planned risk
    size_capped: bool


@dataclass(frozen=True)
class Skipped:
    decision_time: datetime
    reason: str


@dataclass(frozen=True)
class SimulationResult:
    initial_balance: Decimal
    final_equity: Decimal
    trades: tuple[Trade, ...]
    skipped: tuple[Skipped, ...]
    daily_equity: tuple[tuple[date, Decimal], ...]
    peak_equity: Decimal
    max_drawdown: float  # fraction of the running peak, marked to market
    bars_in_market: int
    bars_total: int


@dataclass
class _Pending:
    signal: SignalCandidate
    qty: Decimal
    capped: bool
    earliest: datetime
    expires: datetime


@dataclass
class _Position:
    signal: SignalCandidate
    qty: Decimal
    capped: bool
    entry_time: datetime
    entry_price: Decimal
    legs: list[tuple[Decimal, Decimal]]  # (target price, quantity)
    funding_index: int
    remaining: Decimal
    fees: Decimal
    funding: Decimal = Decimal(0)
    gross: Decimal = Decimal(0)
    exit_value: Decimal = Decimal(0)


def execution_delay(latency: timedelta, execution: timedelta, signal: timedelta) -> timedelta:
    """Delay between the signal candle close and the earliest entry.

    On finer execution candles the latency is rounded up to whole candles. When only the
    signal timeframe is available, anything shorter than one bar becomes "next open".
    """
    if execution < signal:
        return -(-latency // execution) * execution
    return (latency // execution) * execution


class _Simulation:
    def __init__(
        self,
        instrument: Instrument,
        settings: SimulationSettings,
        funding: FundingSchedule,
        peak: Decimal | None,
    ) -> None:
        self.instrument = instrument
        self.settings = settings
        self.funding = funding
        self.cash = settings.initial_balance
        self.peak = max(peak or settings.initial_balance, settings.initial_balance)
        self.max_drawdown = 0.0
        self.pending: _Pending | None = None
        self.position: _Position | None = None
        self.trades: list[Trade] = []
        self.skipped: list[Skipped] = []
        self.daily: dict[date, Decimal] = {}

    def skip(self, signal: SignalCandidate, reason: str) -> None:
        self.skipped.append(Skipped(signal.candle_close_time, reason))

    def accept(self, signal: SignalCandidate, execution: timedelta) -> None:
        if self.pending or self.position:
            self.skip(signal, "position-open")
            return
        idea = signal.idea
        size = position_size(
            idea.entry, idea.stop, self.cash, self.instrument, self.settings.sizing
        )
        if size.rejection:
            self.skip(signal, size.rejection)
            return
        timeframe = signal.series.timeframe.duration
        delay = execution_delay(self.settings.latency, execution, timeframe)
        self.pending = _Pending(
            signal,
            size.qty,
            size.capped,
            earliest=signal.candle_close_time + delay,
            expires=signal.candle_close_time + timeframe * idea.valid_for_bars,
        )

    def try_entry(self, candle: Candle) -> None:
        pending = self.pending
        assert pending is not None
        self.pending = None
        signal, idea = pending.signal, pending.signal.idea
        sign = idea.direction.sign
        if candle.open_time >= pending.expires:
            self.skip(signal, "expired")
            return
        if (candle.open - idea.stop) * sign <= 0:
            self.skip(signal, "price-past-stop")
            return
        if (candle.open - idea.targets[0]) * sign >= 0:
            self.skip(signal, "price-past-target")
            return
        price = self._slipped(candle.open, sign)
        fee = price * pending.qty * self.settings.costs.fee_rate
        self.cash -= fee
        self.position = _Position(
            signal,
            pending.qty,
            pending.capped,
            candle.open_time,
            price,
            self._legs(idea.targets, pending.qty),
            funding_index=bisect_right(self.funding.times, candle.open_time),
            remaining=pending.qty,
            fees=fee,
        )

    def charge_funding(self, candle: Candle) -> None:
        position = self.position
        assert position is not None
        times = self.funding.times
        while position.funding_index < len(times) and times[position.funding_index] <= (
            candle.open_time
        ):
            cost = self.funding.cost(
                position.funding_index,
                position.signal.idea.direction.sign,
                position.remaining * candle.open,
            )
            position.funding += cost
            self.cash -= cost
            position.funding_index += 1

    def check_exits(self, candle: Candle) -> None:
        position = self.position
        assert position is not None
        idea = position.signal.idea
        sign = idea.direction.sign
        worst = candle.low if sign > 0 else candle.high
        best = candle.high if sign > 0 else candle.low
        if (worst - idea.stop) * sign <= 0:  # the stop wins over targets in the same candle
            gapped = (candle.open - idea.stop) * sign <= 0
            level = candle.open if gapped else idea.stop
            self._fill(position, position.remaining, self._slipped(level, -sign))
            self._close(candle.close_time, "stop")
            return
        tick = self.instrument.tick_size
        while position.legs:
            target, qty = position.legs[0]
            if (best - target) * sign < tick:  # a touch is not enough
                return
            position.legs.pop(0)
            self._fill(position, qty, target)
        self._close(candle.close_time, "target")

    def force_close(self, candle: Candle) -> None:
        position = self.position
        assert position is not None
        sign = position.signal.idea.direction.sign
        self._fill(position, position.remaining, self._slipped(candle.close, -sign))
        self._close(candle.close_time, "end-of-data")
        self.mark(candle)

    def mark(self, candle: Candle) -> None:
        equity = self.cash
        if self.position:
            sign = self.position.signal.idea.direction.sign
            equity += sign * (candle.close - self.position.entry_price) * self.position.remaining
        self.daily[candle.open_time.date()] = equity
        self.peak = max(self.peak, equity)
        self.max_drawdown = max(self.max_drawdown, float((self.peak - equity) / self.peak))

    def _slipped(self, price: Decimal, side: int) -> Decimal:
        """Price after slippage for a buy (side +1) or sell (side -1), rounded against us."""
        moved = price * (1 + side * self.settings.costs.slippage)
        rounding = ROUND_CEILING if side > 0 else ROUND_FLOOR
        return round_to_step(moved, self.instrument.tick_size, rounding)

    def _legs(self, targets: tuple[Decimal, ...], qty: Decimal) -> list[tuple[Decimal, Decimal]]:
        count = len(targets)
        part = round_to_step(qty / count, self.instrument.qty_step, ROUND_FLOOR)
        if part <= 0 or part < self.instrument.min_qty:
            return [(targets[0], qty)]  # too small to split
        legs = [(target, part) for target in targets[:-1]]
        return [*legs, (targets[-1], qty - part * (count - 1))]

    def _fill(self, position: _Position, qty: Decimal, price: Decimal) -> None:
        sign = position.signal.idea.direction.sign
        gross = sign * (price - position.entry_price) * qty
        fee = price * qty * self.settings.costs.fee_rate
        self.cash += gross - fee
        position.gross += gross
        position.fees += fee
        position.exit_value += price * qty
        position.remaining -= qty

    def _close(self, moment: datetime, reason: str) -> None:
        position = self.position
        assert position is not None and position.remaining == 0
        self.position = None
        signal, idea = position.signal, position.signal.idea
        net = position.gross - position.fees - position.funding
        planned_risk = abs(idea.entry - idea.stop) * position.qty
        self.trades.append(
            Trade(
                signal.strategy,
                signal.series.symbol,
                idea.direction,
                signal.candle_close_time,
                position.entry_time,
                moment,
                idea.entry,
                position.entry_price,
                idea.stop,
                position.qty,
                position.exit_value / position.qty,
                reason,
                position.gross,
                position.fees,
                position.funding,
                net,
                float(net / planned_risk),
                position.capped,
            )
        )


def simulate(
    signals: Sequence[SignalCandidate],
    candles: Sequence[Candle],
    instrument: Instrument,
    settings: SimulationSettings,
    *,
    start: datetime,
    end: datetime,
    funding: FundingSchedule | None = None,
    peak: Decimal | None = None,
    open_times: Sequence[datetime] | None = None,
) -> SimulationResult:
    """Trade the signals decided in ``[start, end)`` on execution candles of that range.

    ``candles`` must belong to one series and be sorted. ``open_times`` may be passed to
    avoid rebuilding the index across many runs on the same candles.
    """
    opens = open_times if open_times is not None else [c.open_time for c in candles]
    low, high = bisect_left(opens, start), bisect_left(opens, end)
    if low == high:
        raise ValueError("no execution candles in the requested range")
    queue = sorted(
        (s for s in signals if start <= s.candle_close_time < end),
        key=lambda s: s.candle_close_time,
    )
    if any(s.series.symbol != instrument.symbol for s in queue):
        raise ValueError("signals and instrument do not match")
    execution = candles[low].series.timeframe.duration
    run = _Simulation(instrument, settings, funding or FundingSchedule(), peak)
    taken = in_market = 0
    index = low
    while index < high:
        if run.pending is None and run.position is None:
            if taken >= len(queue):
                break  # flat for the rest of the range
            index = bisect_left(opens, queue[taken].candle_close_time, index, high)
            if index >= high:
                break
        candle = candles[index]
        while taken < len(queue) and queue[taken].candle_close_time <= candle.open_time:
            run.accept(queue[taken], execution)
            taken += 1
        if run.position:
            run.charge_funding(candle)
        if run.pending and candle.open_time >= run.pending.earliest:
            run.try_entry(candle)
        if run.position:
            in_market += 1
            run.check_exits(candle)
            run.mark(candle)
        index += 1
    if run.position:
        run.force_close(candles[high - 1])
    if run.pending:
        run.skip(run.pending.signal, "no-data")
    for signal in queue[taken:]:
        run.skip(signal, "no-data")

    return SimulationResult(
        settings.initial_balance,
        run.cash,
        tuple(run.trades),
        tuple(run.skipped),
        _daily_series(run.daily, settings.initial_balance, opens[low], opens[high - 1]),
        run.peak,
        run.max_drawdown,
        in_market,
        high - low,
    )


def _daily_series(
    marks: dict[date, Decimal], initial: Decimal, first: datetime, last: datetime
) -> tuple[tuple[date, Decimal], ...]:
    """One value per calendar day; days without a position keep the previous equity."""
    series = []
    equity = initial
    day = first.date()
    while day <= last.date():
        equity = marks.get(day, equity)
        series.append((day, equity))
        day += timedelta(days=1)
    return tuple(series)
