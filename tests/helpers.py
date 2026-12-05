"""Builders shared by the signal, risk and service tests."""

from datetime import timedelta
from decimal import Decimal

from conftest import INSTRUMENT, SERIES, START, SYMBOL, AlwaysLong, candle, event
from tradingbot.app.control import Controller
from tradingbot.app.service import SignalService
from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.events import CandleEvent, CandleKind
from tradingbot.domain.ideas import Direction
from tradingbot.domain.timeframe import Timeframe
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.persistence.store import Store
from tradingbot.risk.config import AccountConfig
from tradingbot.signals.models import Signal, signal_id

MINUTE = SeriesKey(SYMBOL, Timeframe.M1)
# AlwaysLong has a four-candle window, so the fourth 5-minute candle makes the first signal.
SIGNAL_TIME = START + timedelta(minutes=20)


def d(value) -> Decimal:
    return Decimal(str(value))


def account(**settings) -> AccountConfig:
    settings.setdefault("name", "main")
    settings.setdefault("initial_balance", "10000")
    return AccountConfig.model_validate(settings)


def signal(at=SIGNAL_TIME, *, entry=100, stop=99, targets=(101, 102), strategy="s", **changes):
    return Signal(
        id=signal_id("binance", strategy, SERIES, at, Direction.LONG),
        exchange="binance",
        strategy=strategy,
        series=SERIES,
        candle_close_time=at,
        direction=Direction.LONG,
        entry=d(entry),
        stop=d(stop),
        targets=tuple(d(t) for t in targets),
        valid_until=at + timedelta(minutes=15),
        tick_size=INSTRUMENT.tick_size,
        reason="test",
        checked_until=at,
        **changes,
    )


def minute(index, close=100, *, delay=0, kind=CandleKind.LIVE, start=SIGNAL_TIME, **prices):
    """A 1-minute candle; index 0 opens when the first signal candle closes."""
    body = (d(close), d(prices.get("open_", close)))
    prices.setdefault("high", max(body) + d("0.2"))
    prices.setdefault("low", min(body) - d("0.2"))
    item = candle(index, close, series=MINUTE, start=start, **prices)
    return CandleEvent(item, item.close_time + timedelta(seconds=delay), kind)


class Rig:
    """A service on a database file. ``restart`` rebuilds everything from that file."""

    def __init__(self, path, accounts=None, strategy=None):
        self.path = path
        self.accounts = accounts or [account()]
        self.strategy = strategy or AlwaysLong
        self.store = None
        self.restart()

    def restart(self):
        if self.store:
            self.store.close()
        self.store = Store.sqlite(self.path)
        engine = Engine([StrategyBinding(self.strategy(), INSTRUMENT, SERIES)])
        self.service = SignalService(
            self.store, engine, {SYMBOL: INSTRUMENT}, self.accounts, exchange="binance"
        )
        self.control = Controller(self.store, self.accounts)

    def feed(self, *events):
        for item in events:
            self.service.handle(item)

    def warm(self, bars):
        """What a data source replays to a restarted engine."""
        self.feed(*(event(i, kind=CandleKind.HISTORY) for i in range(bars)))

    def first_signal(self):
        """Four 5-minute candles at 100: entry 100, stop 99, target 101."""
        self.feed(*(event(i) for i in range(4)))

    def read(self, query):
        with self.store.transaction() as tx:
            return query(tx)

    def messages(self, prefix=""):
        found = self.read(lambda tx: tx.messages())
        return [m for m in found if m.key.startswith(prefix)]

    def journal(self, action=None):
        return self.read(lambda tx: tx.journal(action))
