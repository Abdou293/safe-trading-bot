"""A simulated venue: fills come from 1-minute candles, with no network and no keys.

The price rules are the ones the backtester and signal tracking use. Slippage is added to
market and stop fills, and the stop wins over a target inside the same candle.
"""

from collections.abc import Mapping
from decimal import Decimal

from tradingbot.domain.candle import Candle
from tradingbot.domain.fills import stop_reached, target_reached
from tradingbot.domain.ideas import Direction
from tradingbot.domain.instrument import Instrument
from tradingbot.execution.models import Order, OrderState, OrderStatus, Role


class PaperBroker:
    venue = "paper"

    def __init__(self, slippage_bps: Decimal = Decimal(5)) -> None:
        self._slippage = slippage_bps / 10000
        self.instruments: Mapping[str, Instrument] = {}

    async def instrument(self, symbol: str) -> Instrument | None:
        return self.instruments.get(symbol)

    async def market_price(self, symbol: str) -> Decimal | None:
        return None  # the caller uses the last stored price

    async def submit(self, order: Order) -> OrderState:
        return OrderState(OrderStatus.OPEN)

    async def find(self, order: Order) -> OrderState | None:
        return OrderState(OrderStatus.OPEN)  # nothing exists outside the database

    async def cancel(self, order: Order) -> OrderState:
        return OrderState(OrderStatus.CANCELLED, order.filled_qty, order.avg_price)

    async def poll(self, orders: list[Order], candle: Candle | None) -> dict[str, OrderState]:
        if candle is None:
            return {}
        filled: dict[str, OrderState] = {}
        stopped: set[str] = set()
        ready = [
            o
            for o in orders
            if o.symbol == candle.series.symbol and candle.open_time >= o.active_from
        ]
        for order in sorted(ready, key=lambda o: o.role is not Role.STOP):
            price = self._fill_price(order, candle, stopped)
            if price is not None:
                filled[order.client_id] = OrderState(
                    OrderStatus.FILLED, order.qty, price, filled_from=candle.open_time
                )
        return filled

    def _fill_price(self, order: Order, candle: Candle, stopped: set[str]) -> Decimal | None:
        buying = order.side == "buy"
        if order.role in (Role.ENTRY, Role.CLOSE):
            return self._slipped(candle.open, buying)
        assert order.price is not None
        direction = Direction.SHORT if buying else Direction.LONG  # of the position
        if order.role is Role.STOP:
            if not stop_reached(candle, direction, order.price):
                return None
            stopped.add(order.signal_id)
            # A gap through the stop fills at the open, which is worse.
            worse = max if buying else min
            return self._slipped(worse(candle.open, order.price), buying)
        tick = self.instruments[order.symbol].tick_size
        if order.signal_id in stopped or not target_reached(candle, direction, order.price, tick):
            return None
        return order.price

    def _slipped(self, price: Decimal, buying: bool) -> Decimal:
        return price * (1 + self._slippage if buying else 1 - self._slippage)
