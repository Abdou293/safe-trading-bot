"""Orders placed by the optional execution module."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from tradingbot.domain.candle import Candle
from tradingbot.domain.instrument import Instrument


class Role(StrEnum):
    ENTRY = "entry"
    STOP = "stop"
    TARGET = "target"
    CLOSE = "close"  # emergency market exit when a position has no stop


class OrderStatus(StrEnum):
    NEW = "new"  # intent stored; the venue may or may not have it
    OPEN = "open"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


WORKING = (OrderStatus.NEW, OrderStatus.OPEN)


@dataclass(frozen=True)
class Order:
    client_id: str
    signal_id: str
    account: str
    venue: str  # paper | testnet
    symbol: str
    role: Role
    side: str  # buy | sell
    qty: Decimal
    price: Decimal | None  # stop trigger or limit price; None for market orders
    created_at: datetime
    updated_at: datetime
    active_from: datetime  # paper only: the first candle that may fill it
    status: OrderStatus = OrderStatus.NEW
    filled_qty: Decimal = Decimal(0)
    avg_price: Decimal | None = None
    exchange_id: str | None = None

    @property
    def reduce_only(self) -> bool:
        return self.role is not Role.ENTRY


@dataclass(frozen=True)
class OrderState:
    status: OrderStatus
    filled_qty: Decimal = Decimal(0)
    avg_price: Decimal | None = None
    exchange_id: str | None = None
    filled_from: datetime | None = None  # paper: open time of the filling candle


class OrderRejected(Exception):
    """The venue refused the order."""


class Broker(Protocol):
    venue: str

    async def instrument(self, symbol: str) -> Instrument | None: ...

    async def market_price(self, symbol: str) -> Decimal | None: ...

    async def submit(self, order: Order) -> OrderState: ...

    async def find(self, order: Order) -> OrderState | None: ...

    async def cancel(self, order: Order) -> OrderState: ...

    async def poll(self, orders: list[Order], candle: Candle | None) -> dict[str, OrderState]: ...
