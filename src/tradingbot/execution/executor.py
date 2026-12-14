"""Turns signals that passed the risk rules into paper or testnet orders.

Safety rules:

- An order is stored before it is sent, with a client ID derived from the signal, so a
  restart never sends it twice. An entry that cannot be confirmed is not sent again.
- A filled entry gets its stop immediately. A position whose stop is refused or has
  disappeared is closed at market.
- The kill switch and a pause stop new entries at once; the kill switch also cancels
  entries still waiting. Protective orders stay, so no position is left without a stop.
- Results stay apart from the user's own reports and never change the risk ledger.
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Decimal

from tradingbot.app.accounts import KILLED, PAUSED
from tradingbot.data.base import DataSourceError, TransientDataError
from tradingbot.domain.candle import Candle
from tradingbot.domain.events import CandleEvent, CandleKind, MarketEvent
from tradingbot.domain.fills import entry_block
from tradingbot.domain.ideas import Direction
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import round_to_step
from tradingbot.domain.timeframe import Timeframe
from tradingbot.execution.models import (
    WORKING,
    Broker,
    Order,
    OrderRejected,
    OrderState,
    OrderStatus,
    Role,
)
from tradingbot.persistence.store import JournalEntry, Store
from tradingbot.risk.ledger import ZERO, TradeStatus
from tradingbot.signals.models import Signal
from tradingbot.signals.outbox import MessageKind

log = logging.getLogger(__name__)

_SUFFIX = {Role.ENTRY: "e", Role.STOP: "s", Role.TARGET: "t", Role.CLOSE: "c"}


def client_id(signal_id: str, role: Role, number: int = 0) -> str:
    """The same signal and role always give the same ID (exchange limit: 36 characters)."""
    return f"tb-{signal_id}-{_SUFFIX[role]}{number or ''}"


def split_quantity(qty: Decimal, parts: int, instrument: Instrument) -> list[Decimal]:
    """Equal shares for the targets; if a share is too small, the last target takes all."""
    share = round_to_step(qty / parts, instrument.qty_step, ROUND_FLOOR)
    if share <= 0 or share < instrument.min_qty:
        return [ZERO] * (parts - 1) + [qty]
    return [share] * (parts - 1) + [qty - share * (parts - 1)]


class Executor:
    def __init__(
        self,
        store: Store,
        broker: Broker,
        account: str,
        *,
        latency: timedelta = timedelta(seconds=60),
        max_delay: timedelta = timedelta(seconds=60),
    ) -> None:
        self.broker = broker
        self._store = store
        self._account = account
        self._latency = latency
        self._fresh = latency + max_delay  # older signals are never entered
        self._lock = asyncio.Lock()

    async def on_event(self, event: MarketEvent) -> None:
        if not isinstance(event, CandleEvent) or event.kind is CandleKind.HISTORY:
            return
        candle = event.candle if event.series.timeframe is Timeframe.M1 else None
        await self.sync(event.received_at, candle)

    async def sync(self, now: datetime, candle: Candle | None = None) -> None:
        """Bring orders in line with the stored signals. Safe to call at any moment."""
        async with self._lock:
            try:
                await self._recover(now)
                if self._flag(KILLED):
                    await self._cancel_entries(now)
                if candle is not None:
                    await self._drop_stale_entries(candle)
                await self._advance(now, candle)
                await self._enter(now)
                await self._advance(now, None)  # a testnet entry may already be filled
            except (TransientDataError, DataSourceError, OrderRejected) as error:
                log.error("execution: %s", error)  # retried on the next call

    # -- steps ---------------------------------------------------------------------------

    async def _recover(self, now: datetime) -> None:
        """Orders stored but not confirmed, for example after a crash."""
        for order in self._orders(OrderStatus.NEW):
            state = await self.broker.find(order)
            if state is not None:
                self._apply(order, state, now)
            elif order.role is Role.ENTRY:
                self._apply(order, OrderState(OrderStatus.CANCELLED), now)
                self._alert(
                    order, now, "entry was not confirmed and is not sent again; check the venue"
                )
            else:
                await self._submit(order, now)

    async def _cancel_entries(self, now: datetime) -> None:
        for order in self._orders(OrderStatus.OPEN):
            if order.role is Role.ENTRY:
                self._apply(order, await self.broker.cancel(order), now)

    async def _drop_stale_entries(self, candle: Candle) -> None:
        """A resting (paper) entry obeys the same entry rules as signal tracking."""
        for order in self._orders(OrderStatus.OPEN):
            if order.role is not Role.ENTRY or order.symbol != candle.series.symbol:
                continue
            if candle.open_time < order.active_from:
                continue
            signal = self._signal(order.signal_id)
            late = candle.open_time >= signal.valid_until
            if late or entry_block(candle.open, signal.direction, signal.stop, signal.targets[0]):
                self._apply(order, await self.broker.cancel(order), candle.close_time)

    async def _advance(self, now: datetime, candle: Candle | None) -> None:
        """Collect fills, then give every position its protective orders."""
        for _ in range(3):  # a paper entry and its stop can fill inside one candle
            working = self._orders(OrderStatus.OPEN)
            states = await self.broker.poll(working, candle)
            for order in working:
                if order.client_id in states:
                    self._apply(order, states[order.client_id], now)
            if not await self._protect(now):
                return

    async def _protect(self, now: datetime) -> bool:
        """Returns whether any order was added or cancelled."""
        grouped: dict[str, list[Order]] = {}
        for order in self._orders():
            grouped.setdefault(order.signal_id, []).append(order)
        changed = False
        for orders in grouped.values():
            entry = next((o for o in orders if o.role is Role.ENTRY), None)
            if entry is None or entry.status in WORKING or entry.filled_qty <= 0:
                continue
            exits = [o for o in orders if o.role is not Role.ENTRY]
            position = entry.filled_qty - sum((o.filled_qty for o in exits), ZERO)
            if position <= 0:
                for order in exits:
                    if order.status is OrderStatus.OPEN:
                        self._apply(order, await self.broker.cancel(order), now)
                        changed = True
                continue
            stop = next((o for o in exits if o.role is Role.STOP), None)
            if stop is None:
                await self._place_protection(entry, now)
                changed = True
            elif stop.status is OrderStatus.OPEN and stop.qty != position:
                self._save(replace(stop, qty=position, updated_at=now))
            elif stop.status in (OrderStatus.REJECTED, OrderStatus.CANCELLED):
                changed |= await self._emergency_close(entry, exits, position, now)
        return changed

    async def _place_protection(self, entry: Order, now: datetime) -> None:
        signal = self._signal(entry.signal_id)
        instrument = await self.broker.instrument(entry.symbol)
        if instrument is None:
            return
        side = "sell" if signal.direction is Direction.LONG else "buy"

        def order(role: Role, qty: Decimal, price: Decimal, number: int = 0) -> Order:
            return Order(
                client_id(signal.id, role, number),
                signal.id,
                entry.account,
                entry.venue,
                entry.symbol,
                role,
                side,
                qty,
                round_to_step(price, instrument.tick_size, ROUND_HALF_EVEN),
                now,
                now,
                entry.active_from,
            )

        planned = [order(Role.STOP, entry.filled_qty, signal.stop)]
        shares = split_quantity(entry.filled_qty, len(signal.targets), instrument)
        planned += [
            order(Role.TARGET, share, target, number)
            for number, (share, target) in enumerate(zip(shares, signal.targets, strict=True), 1)
            if share > 0
        ]
        for item in planned:
            self._save(item)  # every intent is stored before anything is sent
        for item in planned:
            await self._submit(item, now)

    async def _emergency_close(
        self, entry: Order, exits: Sequence[Order], position: Decimal, now: datetime
    ) -> bool:
        if any(o.role is Role.CLOSE for o in exits):
            return False
        order = Order(
            client_id(entry.signal_id, Role.CLOSE),
            entry.signal_id,
            entry.account,
            entry.venue,
            entry.symbol,
            Role.CLOSE,
            "sell" if entry.side == "buy" else "buy",
            position,
            None,
            now,
            now,
            entry.active_from,
        )
        self._save(order)
        self._alert(order, now, "position has no stop; closing it at market")
        await self._submit(order, now)
        return True

    async def _enter(self, now: datetime) -> None:
        with self._store.transaction() as tx:
            if tx.flag(KILLED) or tx.flag(PAUSED):
                return
            candidates = []
            for signal in tx.active_signals():
                trade = tx.trade(self._account, signal.id)
                if trade is None or trade.status not in (TradeStatus.RESERVED, TradeStatus.FILLED):
                    continue
                if tx.order(client_id(signal.id, Role.ENTRY)) is not None:
                    continue
                if signal.targets_hit or now >= signal.valid_until:
                    continue
                if now - signal.candle_close_time > self._fresh:
                    continue
                candidates.append((signal, trade.planned_qty))
        for signal, planned in candidates:
            await self._open(signal, planned, now)

    async def _open(self, signal: Signal, planned: Decimal, now: datetime) -> None:
        symbol = signal.series.symbol
        if self._busy(symbol):
            self._note(signal, now, "not executed: the symbol already has a position or order")
            return
        instrument = await self.broker.instrument(symbol)
        if instrument is None:
            return  # precision rules are not known yet
        price = await self.broker.market_price(symbol)
        if price is None:
            with self._store.transaction() as tx:
                price = tx.marks().get(symbol, signal.entry)
        blocked = entry_block(price, signal.direction, signal.stop, signal.targets[0])
        if blocked:
            self._note(signal, now, f"not executed: {blocked} on {self.broker.venue}")
            return
        qty = round_to_step(planned, instrument.qty_step, ROUND_FLOOR)
        if qty <= 0 or qty < instrument.min_qty or qty * price < instrument.min_notional:
            self._note(signal, now, "not executed: size below the venue minimum")
            return
        order = Order(
            client_id(signal.id, Role.ENTRY),
            signal.id,
            self._account,
            self.broker.venue,
            symbol,
            Role.ENTRY,
            "buy" if signal.direction is Direction.LONG else "sell",
            qty,
            None,
            now,
            now,
            signal.candle_close_time + self._latency,
        )
        self._save(order)
        self._note(signal, now, f"{self.broker.venue} entry order for {qty:f}")
        await self._submit(order, now)

    # -- helpers -------------------------------------------------------------------------

    async def _submit(self, order: Order, now: datetime) -> None:
        try:
            self._apply(order, await self.broker.submit(order), now)
        except TransientDataError as error:
            log.error("execution: %s not confirmed: %s", order.client_id, error)
        except OrderRejected as error:
            # A "duplicate ID" answer means the venue already has this order.
            existing = await self.broker.find(order)
            if existing is not None:
                self._apply(order, existing, now)
                return
            self._apply(order, OrderState(OrderStatus.REJECTED), now)
            self._alert(order, now, f"order refused: {error}")

    def _apply(self, order: Order, state: OrderState, now: datetime) -> None:
        updated = replace(
            order,
            status=state.status,
            filled_qty=state.filled_qty,
            avg_price=state.avg_price,
            exchange_id=state.exchange_id or order.exchange_id,
            active_from=state.filled_from or order.active_from,
        )
        if updated != order:
            self._save(replace(updated, updated_at=now))

    def _orders(self, *statuses: OrderStatus) -> list[Order]:
        with self._store.transaction() as tx:
            return tx.orders(self.broker.venue, *statuses)

    def _save(self, order: Order) -> None:
        with self._store.transaction() as tx:
            tx.save_order(order)

    def _flag(self, name: str) -> bool:
        with self._store.transaction() as tx:
            return tx.flag(name)

    def _signal(self, signal_id: str) -> Signal:
        with self._store.transaction() as tx:
            signal = tx.signal(signal_id)
        assert signal is not None
        return signal

    def _busy(self, symbol: str) -> bool:
        orders = [o for o in self._orders() if o.symbol == symbol]
        if any(o.status in WORKING for o in orders):
            return True
        net: dict[str, Decimal] = {}
        for o in orders:
            sign = 1 if o.role is Role.ENTRY else -1
            net[o.signal_id] = net.get(o.signal_id, ZERO) + sign * o.filled_qty
        return any(value > 0 for value in net.values())

    def _note(self, signal: Signal, now: datetime, text: str) -> None:
        with self._store.transaction() as tx:
            tx.record(
                JournalEntry(
                    f"execution:{signal.id}:{text}",
                    now,
                    "execution",
                    text,
                    signal.series.symbol,
                    signal_id=signal.id,
                    account=self._account,
                    strategy=signal.strategy,
                )
            )

    def _alert(self, order: Order, now: datetime, text: str) -> None:
        key = f"execution:{order.client_id}:{text}"[:200]
        message = f"EXECUTION ({order.venue}) {order.symbol} signal {order.signal_id}: {text}"
        with self._store.transaction() as tx:
            tx.record(
                JournalEntry(key, now, "health", text, order.symbol, signal_id=order.signal_id)
            )
            tx.enqueue(key, MessageKind.HEALTH, message, now)
