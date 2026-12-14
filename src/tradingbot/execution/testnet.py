"""Bybit TESTNET orders through CCXT. Fake money only.

Only market, stop and reduce-only limit orders are placed, queried and cancelled. The
client is checked against the testnet allow-list before every order.
"""

from collections.abc import Awaitable
from decimal import Decimal
from typing import Any, TypeVar

import ccxt
import ccxt.async_support as ccxt_async

from tradingbot.data.base import TransientDataError
from tradingbot.data.ccxt_adapter import CcxtFetcher
from tradingbot.domain.candle import Candle
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import to_decimal
from tradingbot.execution.guard import LiveExecutionRefused, require_testnet
from tradingbot.execution.models import Order, OrderRejected, OrderState, OrderStatus, Role

T = TypeVar("T")

STATUSES = {
    "open": OrderStatus.OPEN,
    "closed": OrderStatus.FILLED,
    "canceled": OrderStatus.CANCELLED,
    "expired": OrderStatus.CANCELLED,
    "rejected": OrderStatus.REJECTED,
}


class TestnetBroker:
    __test__ = False  # not a pytest class
    venue = "testnet"

    def __init__(self, key: str, secret: str, client: Any = None) -> None:
        if client is None:
            client = ccxt_async.bybit(
                {
                    "apiKey": key,
                    "secret": secret,
                    "enableRateLimit": True,
                    "options": {"defaultType": "swap"},
                }
            )
            client.set_sandbox_mode(True)
        require_testnet(client)
        self._client = client
        self._markets = CcxtFetcher("bybit", client)

    async def verify_key(self) -> None:
        """Refuse a key that can move funds, even on the testnet."""
        response = await self._call(self._client.privateGetV5UserQueryApi())
        permissions = (response.get("result") or {}).get("permissions")
        if permissions is None:
            raise LiveExecutionRefused("refused: the permissions of the API key are unknown")
        if permissions.get("Wallet"):
            raise LiveExecutionRefused(
                "refused: the API key has wallet permissions (transfer or withdrawal). "
                "Create a trade-only testnet key."
            )

    async def instrument(self, symbol: str) -> Instrument | None:
        return await self._markets.instrument(symbol)

    async def market_price(self, symbol: str) -> Decimal | None:
        ticker = await self._call(self._client.fetch_ticker(symbol))
        return None if ticker.get("last") is None else to_decimal(ticker["last"])

    async def submit(self, order: Order) -> OrderState:
        require_testnet(self._client)
        params: dict[str, Any] = {"clientOrderId": order.client_id}
        kind, price = "market", None
        if order.reduce_only:
            params["reduceOnly"] = True
        if order.role is Role.STOP:
            params["triggerPrice"] = f"{order.price:f}"
            params["triggerDirection"] = "below" if order.side == "sell" else "above"
        elif order.role is Role.TARGET:
            kind, price = "limit", f"{order.price:f}"
        # Amounts travel as text, so no binary rounding can creep in.
        response = await self._call(
            self._client.create_order(
                order.symbol, kind, order.side, f"{order.qty:f}", price, params
            )
        )
        return OrderState(OrderStatus.OPEN, exchange_id=response.get("id"))

    async def find(self, order: Order) -> OrderState | None:
        query = {"orderLinkId": order.client_id}
        for fetch in (
            self._client.fetch_open_orders,
            self._client.fetch_canceled_and_closed_orders,
        ):
            for row in await self._call(fetch(order.symbol, params=dict(query))):
                if row.get("clientOrderId") == order.client_id:
                    return _state(row)
        return None

    async def cancel(self, order: Order) -> OrderState:
        require_testnet(self._client)
        found = await self.find(order)
        if found is None:
            return OrderState(OrderStatus.CANCELLED, order.filled_qty, order.avg_price)
        if found.status is not OrderStatus.OPEN:
            return found
        await self._call(self._client.cancel_order(found.exchange_id, order.symbol))
        return await self.find(order) or OrderState(
            OrderStatus.CANCELLED, found.filled_qty, found.avg_price, found.exchange_id
        )

    async def poll(self, orders: list[Order], candle: Candle | None) -> dict[str, OrderState]:
        found = {}
        for order in orders:
            state = await self.find(order)
            if state is not None:
                found[order.client_id] = state
        return found

    async def close(self) -> None:
        await self._client.close()

    @staticmethod
    async def _call(request: Awaitable[T]) -> T:
        try:
            return await request
        except ccxt.NetworkError as error:
            raise TransientDataError(str(error)) from error
        except ccxt.BaseError as error:
            raise OrderRejected(str(error)) from error


def _state(row: dict[str, Any]) -> OrderState:
    status = STATUSES.get(row.get("status") or "open", OrderStatus.OPEN)
    filled = to_decimal(row.get("filled") or 0)
    average = row.get("average")
    return OrderState(
        status,
        filled,
        to_decimal(average) if average and filled else None,
        row.get("id"),
    )
