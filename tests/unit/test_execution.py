"""Optional paper and testnet execution: refusals, safety rules and idempotency."""

import asyncio
import re
from datetime import timedelta
from pathlib import Path

import ccxt.async_support as ccxt_async
import pytest
import yaml
from pydantic import ValidationError

from conftest import INSTRUMENT, SYMBOL
from helpers import SIGNAL_TIME, Rig, d, minute
from tradingbot.app.cli import build_executor, signals
from tradingbot.app.config import AppConfig, ExecutionMode
from tradingbot.app.secrets import MissingSecret
from tradingbot.app.secrets import testnet_secrets as load_secrets
from tradingbot.data.base import TransientDataError
from tradingbot.execution.executor import Executor, client_id, split_quantity
from tradingbot.execution.guard import LiveExecutionRefused, require_testnet
from tradingbot.execution.models import OrderRejected, OrderState, OrderStatus, Role
from tradingbot.execution.paper import PaperBroker
from tradingbot.execution.testnet import TestnetBroker
from tradingbot.journal.records import records
from tradingbot.risk.ledger import TradeStatus

SOURCE = Path(__file__).resolve().parents[2] / "src"


def config(**execution) -> AppConfig:
    return AppConfig.model_validate(
        {
            "accounts": [{"name": "main", "initial_balance": "10000"}],
            "strategies": [{"name": "sma_crossover", "symbol": SYMBOL, "timeframe": "5m"}],
            "execution": execution,
        }
    )


# -- refusal to trade live ----------------------------------------------------------------


@pytest.mark.parametrize("mode", ["live", "LIVE", "real", "mainnet", True])
def test_live_execution_is_refused_by_the_configuration(mode):
    with pytest.raises(ValidationError, match="never trades real money"):
        config(mode=mode, account="main")


def test_execution_is_off_by_default_and_yaml_off_means_off():
    assert config().execution.mode is ExecutionMode.OFF
    assert config(**yaml.safe_load("mode: off")).execution.mode is ExecutionMode.OFF
    with pytest.raises(ValidationError, match=r"execution\.account"):
        config(mode="paper")


def test_no_executor_exists_when_execution_is_off(tmp_path):
    rig = Rig(tmp_path / "bot.db")
    assert asyncio.run(build_executor(config(), rig.store)) is None


def test_a_mainnet_client_is_refused():
    client = ccxt_async.bybit()
    with pytest.raises(LiveExecutionRefused):
        require_testnet(client)
    with pytest.raises(LiveExecutionRefused):
        TestnetBroker("k", "s", client)


def test_a_testnet_flag_with_a_live_address_is_refused():
    client = ccxt_async.bybit()
    client.set_sandbox_mode(True)
    require_testnet(client)
    client.urls["api"]["private"] = "https://api.bybit.com"
    with pytest.raises(LiveExecutionRefused, match=r"api\.bybit\.com"):
        require_testnet(client)


def test_the_source_has_no_code_that_moves_funds():
    calls = re.compile(r"\.(withdraw|transfer)\w*\(|privatePost|sapiPost|fetch_deposit_address")
    found = [p.name for p in SOURCE.rglob("*.py") if calls.search(p.read_text("utf-8"))]
    assert found == []


def test_testnet_keys_are_required_and_never_printed(tmp_path):
    with pytest.raises(MissingSecret):
        load_secrets(tmp_path / ".env", {"HOME": "x"})
    secrets = load_secrets(
        tmp_path / ".env",
        {"EXCHANGE_TESTNET_API_KEY": "abc123", "EXCHANGE_TESTNET_API_SECRET": "def456"},
    )
    assert "abc123" not in repr(secrets) and "def456" not in repr(secrets)


# -- paper --------------------------------------------------------------------------------


class Paper(Rig):
    """The signal service and the paper executor over one database file."""

    def restart(self):
        super().restart()
        broker = PaperBroker(d(0))
        broker.instruments = {SYMBOL: INSTRUMENT}
        self.executor = Executor(self.store, broker, "main")

    def signal(self):
        self.first_signal()
        self.sync(SIGNAL_TIME + timedelta(seconds=1))

    def sync(self, now):
        asyncio.run(self.executor.sync(now))

    def tick(self, index, close=100, **prices):
        event = minute(index, close, **prices)
        self.service.handle(event)
        asyncio.run(self.executor.on_event(event))

    def orders(self):
        return {(o.role, o.client_id[-1]): o for o in self.read(lambda tx: tx.orders())}

    def statuses(self):
        return {key: order.status for key, order in self.orders().items()}

    def row(self):
        [row] = [r for r in self.read(lambda tx: records(tx, self.accounts)) if r.execution_source]
        return row


@pytest.fixture
def paper(tmp_path):
    return Paper(tmp_path / "bot.db")


ENTRY, STOP, T1 = (Role.ENTRY, "e"), (Role.STOP, "s"), (Role.TARGET, "1")


def test_an_allowed_signal_becomes_one_entry_order(paper):
    paper.signal()
    paper.sync(SIGNAL_TIME + timedelta(seconds=10))
    paper.restart()
    paper.sync(SIGNAL_TIME + timedelta(seconds=20))
    [order] = paper.read(lambda tx: tx.orders())
    assert order.role is Role.ENTRY and order.qty == d(100) and order.side == "buy"
    assert order.client_id == client_id(order.signal_id, Role.ENTRY)


def test_a_filled_entry_gets_a_stop_and_targets_and_closes(paper):
    paper.signal()
    paper.tick(1)  # opens one latency after the signal
    assert paper.statuses() == {
        ENTRY: OrderStatus.FILLED,
        STOP: OrderStatus.OPEN,
        T1: OrderStatus.OPEN,
    }
    paper.tick(2, 101, high=d(103), low=d("100.5"))  # through the target
    assert paper.statuses() == {
        ENTRY: OrderStatus.FILLED,
        STOP: OrderStatus.CANCELLED,
        T1: OrderStatus.FILLED,
    }
    row = paper.row()
    assert (row.execution_source, row.execution_state) == ("paper", "closed")
    assert row.execution_pnl > 0


def test_the_stop_wins_and_a_loss_is_shown(paper):
    paper.signal()
    paper.tick(1, high=d(103), low=d(98))  # both sides inside the entry candle
    statuses = paper.statuses()
    assert statuses[STOP] is OrderStatus.FILLED
    assert statuses[T1] is OrderStatus.CANCELLED
    assert paper.row().execution_pnl < 0


def test_automatic_results_never_touch_the_risk_ledger(paper):
    paper.signal()
    paper.tick(1, high=d(103), low=d(98))
    [trade] = paper.read(lambda tx: tx.trades())
    assert trade.status is TradeStatus.RESERVED and trade.exits == ()
    assert paper.row().pnl is None and paper.row().status == "unreported"


def test_slippage_makes_fills_worse(tmp_path):
    rig = Paper(tmp_path / "bot.db")
    rig.executor.broker._slippage = d("0.001")
    rig.signal()
    rig.tick(1)
    assert rig.orders()[ENTRY].avg_price == d("100.1")


@pytest.mark.parametrize("switch", ["kill", "pause"])
def test_no_entry_after_kill_or_pause(paper, switch):
    paper.first_signal()
    getattr(paper.control, switch)(SIGNAL_TIME)
    paper.sync(SIGNAL_TIME + timedelta(seconds=1))
    assert paper.read(lambda tx: tx.orders()) == []


def test_kill_cancels_a_waiting_entry(paper):
    paper.signal()
    paper.control.kill(SIGNAL_TIME + timedelta(seconds=5))
    paper.sync(SIGNAL_TIME + timedelta(seconds=6))
    assert paper.statuses() == {ENTRY: OrderStatus.CANCELLED}


def test_kill_keeps_the_protective_stop_of_an_open_position(paper):
    paper.signal()
    paper.tick(1)
    paper.control.kill(SIGNAL_TIME + timedelta(minutes=2))
    paper.sync(SIGNAL_TIME + timedelta(minutes=2))
    assert paper.statuses()[STOP] is OrderStatus.OPEN


def test_an_old_signal_is_not_entered(paper):
    paper.first_signal()
    paper.sync(SIGNAL_TIME + timedelta(minutes=10))
    assert paper.read(lambda tx: tx.orders()) == []


def test_small_shares_go_to_the_last_target():
    assert split_quantity(d(100), 2, INSTRUMENT) == [d(50), d(50)]
    tiny = INSTRUMENT.min_qty
    assert split_quantity(tiny, 2, INSTRUMENT) == [d(0), tiny]


# -- testnet against a fake exchange ------------------------------------------------------


class FakeBroker:
    """A venue that remembers what it accepted, like an exchange does."""

    venue = "testnet"

    def __init__(self):
        self.accepted: dict[str, OrderState] = {}
        self.sent: list[str] = []
        self.failures: dict[Role, Exception] = {}
        self.lose_answer = False

    async def instrument(self, symbol):
        return INSTRUMENT

    async def market_price(self, symbol):
        return d(100)

    async def submit(self, order):
        if order.role in self.failures:
            raise self.failures[order.role]
        self.sent.append(order.client_id)
        state = OrderState(OrderStatus.OPEN, exchange_id="x")
        if order.role in (Role.ENTRY, Role.CLOSE):
            state = OrderState(OrderStatus.FILLED, order.qty, d(100), "x")
        self.accepted[order.client_id] = state
        if self.lose_answer:
            raise TransientDataError("timeout")
        return state

    async def find(self, order):
        return self.accepted.get(order.client_id)

    async def cancel(self, order):
        self.accepted[order.client_id] = OrderState(OrderStatus.CANCELLED)
        return self.accepted[order.client_id]

    async def poll(self, orders, candle):
        return {
            o.client_id: self.accepted[o.client_id] for o in orders if o.client_id in self.accepted
        }


def venue(tmp_path, broker):
    rig = Rig(tmp_path / "bot.db")
    rig.first_signal()
    rig.executor = Executor(rig.store, broker, "main")
    return rig


def sync(rig, seconds=1):
    asyncio.run(rig.executor.sync(SIGNAL_TIME + timedelta(seconds=seconds)))
    return {o.role: o for o in rig.read(lambda tx: tx.orders())}


def test_a_filled_entry_is_protected_at_once(tmp_path):
    broker = FakeBroker()
    orders = sync(venue(tmp_path, broker))
    assert orders[Role.ENTRY].status is OrderStatus.FILLED
    assert orders[Role.STOP].status is OrderStatus.OPEN and orders[Role.STOP].qty == d(100)


def test_an_unanswered_order_is_found_again_and_never_sent_twice(tmp_path):
    broker = FakeBroker()
    broker.lose_answer = True
    rig = venue(tmp_path, broker)
    assert sync(rig)[Role.ENTRY].status is OrderStatus.NEW
    broker.lose_answer = False
    for seconds in (2, 3, 4):
        orders = sync(rig, seconds)
    assert orders[Role.ENTRY].status is OrderStatus.FILLED
    assert len(broker.sent) == len(set(broker.sent)) == 3


def test_an_entry_the_venue_never_got_is_not_sent_again(tmp_path):
    broker = FakeBroker()
    broker.failures[Role.ENTRY] = TransientDataError("down")
    rig = venue(tmp_path, broker)
    sync(rig)
    broker.failures.clear()
    assert sync(rig, 2)[Role.ENTRY].status is OrderStatus.CANCELLED
    assert broker.sent == [] and rig.messages("execution:")


def test_a_refused_stop_closes_the_position(tmp_path):
    broker = FakeBroker()
    broker.failures[Role.STOP] = OrderRejected("would trigger immediately")
    rig = venue(tmp_path, broker)
    orders = sync(rig)
    assert orders[Role.STOP].status is OrderStatus.REJECTED
    assert orders[Role.CLOSE].status is OrderStatus.FILLED
    assert orders[Role.CLOSE].side == "sell"
    assert any("no stop" in m.text for m in rig.messages("execution:"))


class KeyClient:
    def __init__(self, permissions):
        self.permissions = permissions
        self.isSandboxModeEnabled = True
        self.urls = {"api": "https://api-testnet.bybit.com"}

    def implode_hostname(self, url):
        return url

    async def privateGetV5UserQueryApi(self):
        return {"result": {"permissions": self.permissions}}


@pytest.mark.parametrize(
    "permissions", [{"Wallet": ["Withdraw"]}, {"Wallet": ["AccountTransfer"]}, None]
)
def test_a_key_that_can_move_funds_is_refused(permissions):
    broker = TestnetBroker("k", "s", KeyClient(permissions))
    with pytest.raises(LiveExecutionRefused):
        asyncio.run(broker.verify_key())


def test_a_trade_only_key_is_accepted():
    broker = TestnetBroker("k", "s", KeyClient({"Wallet": [], "ContractTrade": ["Order"]}))
    asyncio.run(broker.verify_key())


def test_the_command_refuses_to_start_in_live_mode(tmp_path):
    path = tmp_path / "live.yaml"
    path.write_text(
        "execution: {mode: live, account: main}\n"
        "accounts: [{name: main, initial_balance: '10000'}]\n"
        f"strategies: [{{name: sma_crossover, symbol: '{SYMBOL}', timeframe: 5m}}]\n"
    )
    with pytest.raises(SystemExit, match="never trades real money"):
        asyncio.run(signals(path, tmp_path / "bot.db", telegram=False))
    assert not (tmp_path / "bot.db").exists()
