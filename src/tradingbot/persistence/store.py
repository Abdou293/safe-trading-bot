"""The only module that talks to the database."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine as DbEngine
from sqlalchemy.orm import Session

from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.ideas import Direction
from tradingbot.domain.timeframe import Timeframe
from tradingbot.execution.models import WORKING, Order, OrderStatus, Role
from tradingbot.persistence import schema as s
from tradingbot.risk.ledger import Exit, Trade, TradeStatus
from tradingbot.risk.tracker import AccountState, Lock
from tradingbot.signals.models import ACTIVE, Signal, SignalStatus
from tradingbot.signals.outbox import Message, MessageKind, MessageStatus

MIGRATIONS = Path(__file__).parent / "migrations"


@dataclass(frozen=True)
class JournalEntry:
    key: str  # equal keys are recorded once, so replayed data adds nothing
    at: datetime
    action: str  # signal | suppressed | blocked | health | report | control
    reason: str
    symbol: str
    signal_id: str | None = None
    account: str | None = None
    strategy: str | None = None
    timeframe: str | None = None
    direction: str | None = None
    entry: Decimal | None = None
    stop: Decimal | None = None


StrategyKey = tuple[str, str, str]  # strategy, symbol, timeframe


@dataclass(frozen=True)
class Annotation:
    signal_id: str
    kind: str
    value: str
    at: datetime


class Store:
    def __init__(self, url: str, *, durable: bool = True) -> None:
        self.url = url
        self._engine = create_engine(url)
        if self._engine.dialect.name == "sqlite":
            _configure_sqlite(self._engine, durable)
        self.migrate()

    @classmethod
    def sqlite(cls, path: Path, *, durable: bool = True) -> "Store":
        """``durable=False`` is only for data that can be rebuilt, such as the demo."""
        path.parent.mkdir(parents=True, exist_ok=True)
        return cls(f"sqlite:///{path.as_posix()}", durable=durable)

    @property
    def db_engine(self) -> DbEngine:
        return self._engine

    def migrate(self) -> None:
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS))
        with self._engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")

    @contextmanager
    def transaction(self) -> Iterator["Transaction"]:
        """Everything inside is committed together, or not at all."""
        with Session(self._engine) as session, session.begin():
            yield Transaction(session)

    def close(self) -> None:
        self._engine.dispose()


def _configure_sqlite(engine: DbEngine, durable: bool) -> None:
    @event.listens_for(engine, "connect")
    def pragmas(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        # A sent-marker must survive a crash.
        cursor.execute(f"PRAGMA synchronous={'FULL' if durable else 'OFF'}")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


class Transaction:
    def __init__(self, session: Session) -> None:
        self._session = session

    # -- cursors -----------------------------------------------------------------------

    def cursors(self) -> dict[SeriesKey, datetime]:
        rows = self._session.scalars(select(s.CursorRow))
        return {SeriesKey(r.symbol, Timeframe(r.timeframe)): r.last_close for r in rows}

    def advance_cursor(self, series: SeriesKey, close_time: datetime) -> None:
        row = self._session.get(s.CursorRow, (series.symbol, series.timeframe.value))
        if row is None:
            self._session.add(
                s.CursorRow(
                    symbol=series.symbol, timeframe=series.timeframe.value, last_close=close_time
                )
            )
        elif close_time > row.last_close:
            row.last_close = close_time

    # -- signals -----------------------------------------------------------------------

    def signal(self, signal_id: str) -> Signal | None:
        row = self._session.get(s.SignalRow, signal_id)
        return None if row is None else _signal(row)

    def active_signals(self, symbol: str | None = None) -> list[Signal]:
        query = select(s.SignalRow).where(s.SignalRow.status.in_([a.value for a in ACTIVE]))
        if symbol is not None:
            query = query.where(s.SignalRow.symbol == symbol)
        query = query.order_by(s.SignalRow.candle_close_time, s.SignalRow.id)
        return [_signal(row) for row in self._session.scalars(query)]

    def signals(self) -> list[Signal]:
        query = select(s.SignalRow).order_by(s.SignalRow.candle_close_time, s.SignalRow.id)
        return [_signal(row) for row in self._session.scalars(query)]

    def save_signal(self, signal: Signal) -> None:
        self._session.merge(
            s.SignalRow(
                id=signal.id,
                exchange=signal.exchange,
                strategy=signal.strategy,
                symbol=signal.series.symbol,
                timeframe=signal.series.timeframe.value,
                candle_close_time=signal.candle_close_time,
                direction=signal.direction.value,
                entry=signal.entry,
                stop=signal.stop,
                targets=json.dumps([str(t) for t in signal.targets]),
                valid_until=signal.valid_until,
                tick_size=signal.tick_size,
                reason=signal.reason,
                checked_until=signal.checked_until,
                status=signal.status.value,
                targets_hit=signal.targets_hit,
                outcome=signal.outcome,
                closed_at=signal.closed_at,
            )
        )
        self._session.flush()

    # -- trades ------------------------------------------------------------------------

    def trade(self, account: str, signal_id: str) -> Trade | None:
        row = self._session.get(s.TradeRow, (account, signal_id))
        return None if row is None else self._trades([row])[0]

    def trades(self, account: str | None = None, signal_id: str | None = None) -> list[Trade]:
        query = select(s.TradeRow).order_by(s.TradeRow.created_at, s.TradeRow.signal_id)
        if account is not None:
            query = query.where(s.TradeRow.account == account)
        if signal_id is not None:
            query = query.where(s.TradeRow.signal_id == signal_id)
        return self._trades(list(self._session.scalars(query)))

    def save_trade(self, trade: Trade) -> None:
        """Saves the trade itself; exits are only ever appended with ``add_exit``."""
        self._session.merge(
            s.TradeRow(
                account=trade.account,
                signal_id=trade.signal.id,
                planned_qty=trade.planned_qty,
                created_at=trade.created_at,
                status=trade.status.value,
                fill_qty=trade.fill_qty,
                fill_price=trade.fill_price,
                filled_at=trade.filled_at,
            )
        )
        self._session.flush()

    def add_exit(self, account: str, signal_id: str, item: Exit) -> None:
        self._session.add(
            s.ExitRow(
                account=account,
                signal_id=signal_id,
                qty=item.qty,
                price=item.price,
                pnl=item.pnl,
                at=item.at,
            )
        )
        self._session.flush()

    def _trades(self, rows: list[s.TradeRow]) -> list[Trade]:
        """Signals and exits are loaded together, so history does not slow each event down."""
        if not rows:
            return []
        ids = {row.signal_id for row in rows}
        query = select(s.SignalRow).where(s.SignalRow.id.in_(ids))
        signals = {row.id: _signal(row) for row in self._session.scalars(query)}
        exits: dict[tuple[str, str], list[Exit]] = {}
        query = select(s.ExitRow).where(s.ExitRow.signal_id.in_(ids)).order_by(s.ExitRow.id)
        for e in self._session.scalars(query):
            exits.setdefault((e.account, e.signal_id), []).append(Exit(e.qty, e.price, e.pnl, e.at))
        return [
            Trade(
                row.account,
                signals[row.signal_id],
                row.planned_qty,
                row.created_at,
                TradeStatus(row.status),
                row.fill_qty,
                row.fill_price,
                row.filled_at,
                tuple(exits.get((row.account, row.signal_id), ())),
            )
            for row in rows
        ]

    # -- accounts and prices -----------------------------------------------------------

    def account_state(self, account: str) -> AccountState | None:
        row = self._session.get(s.AccountStateRow, account)
        if row is None:
            return None
        data = json.loads(row.data)
        return AccountState(
            account,
            day=_date(data["day"]),
            peak=Decimal(data["peak"]),
            day_start_unrealised={k: Decimal(v) for k, v in data["day_start_unrealised"].items()},
            daily_lock=_lock(data["daily_lock"]),
            drawdown_lock=_lock(data["drawdown_lock"]),
            reset_at=_time(data["reset_at"]),
        )

    def save_account_state(self, state: AccountState) -> None:
        data = {
            "day": state.day and state.day.isoformat(),
            "peak": str(state.peak),
            "day_start_unrealised": {k: str(v) for k, v in state.day_start_unrealised.items()},
            "daily_lock": _lock_data(state.daily_lock),
            "drawdown_lock": _lock_data(state.drawdown_lock),
            "reset_at": state.reset_at and state.reset_at.isoformat(),
        }
        self._session.merge(s.AccountStateRow(account=state.account, data=json.dumps(data)))

    def marks(self) -> dict[str, Decimal]:
        return {row.symbol: row.price for row in self._session.scalars(select(s.MarkRow))}

    def set_mark(self, symbol: str, price: Decimal, at: datetime) -> None:
        row = self._session.get(s.MarkRow, symbol)
        if row is None:
            self._session.add(s.MarkRow(symbol=symbol, price=price, at=at))
            self._session.flush()
        elif at >= row.at:
            row.price, row.at = price, at

    # -- journal -----------------------------------------------------------------------

    def record(self, entry: JournalEntry) -> bool:
        exists = self._session.scalar(select(s.JournalRow.id).where(s.JournalRow.key == entry.key))
        if exists is not None:
            return False
        self._session.add(s.JournalRow(**vars(entry)))
        self._session.flush()
        return True

    def journal(self, action: str | None = None) -> list[JournalEntry]:
        query = select(s.JournalRow).order_by(s.JournalRow.id)
        if action is not None:
            query = query.where(s.JournalRow.action == action)
        fields = JournalEntry.__dataclass_fields__
        return [
            JournalEntry(**{name: getattr(row, name) for name in fields})
            for row in self._session.scalars(query)
        ]

    # -- outbox ------------------------------------------------------------------------

    def enqueue(
        self,
        key: str,
        kind: MessageKind,
        text: str,
        at: datetime,
        *,
        signal_id: str | None = None,
        expires_at: datetime | None = None,
    ) -> bool:
        """Queue a message once: a key that was ever used is ignored."""
        if self.message(key) is not None:
            return False
        self._session.add(
            s.MessageRow(
                key=key,
                kind=kind.value,
                text=text,
                status=MessageStatus.PENDING.value,
                created_at=at,
                updated_at=at,
                expires_at=expires_at,
                signal_id=signal_id,
                attempts=0,
            )
        )
        self._session.flush()
        return True

    def message(self, key: str) -> Message | None:
        row = self._session.scalar(select(s.MessageRow).where(s.MessageRow.key == key))
        return None if row is None else _message(row)

    def messages(self, *statuses: MessageStatus) -> list[Message]:
        query = select(s.MessageRow).order_by(s.MessageRow.id)
        if statuses:
            query = query.where(s.MessageRow.status.in_([v.value for v in statuses]))
        return [_message(row) for row in self._session.scalars(query)]

    def set_message_status(
        self, key: str, status: MessageStatus, at: datetime, *, attempted: bool = False
    ) -> None:
        row = self._session.scalar(select(s.MessageRow).where(s.MessageRow.key == key))
        assert row is not None
        row.status, row.updated_at = status.value, at
        row.attempts += int(attempted)
        self._session.flush()

    def release_reservations(self, signal_id: str) -> None:
        """The signal never reached the user, so nothing can have been traded on it."""
        for row in self._session.scalars(
            select(s.TradeRow).where(
                s.TradeRow.signal_id == signal_id,
                s.TradeRow.status == TradeStatus.RESERVED.value,
            )
        ):
            row.status = TradeStatus.RELEASED.value
        self._session.flush()

    # -- orders ------------------------------------------------------------------------

    def order(self, client_id: str) -> Order | None:
        row = self._session.get(s.OrderRow, client_id)
        return None if row is None else _order(row)

    def orders(self, venue: str | None = None, *statuses: OrderStatus) -> list[Order]:
        query = select(s.OrderRow).order_by(s.OrderRow.created_at, s.OrderRow.client_id)
        if venue is not None:
            query = query.where(s.OrderRow.venue == venue)
        if statuses:
            query = query.where(s.OrderRow.status.in_([v.value for v in statuses]))
        return [_order(row) for row in self._session.scalars(query)]

    def order_symbols(self) -> set[str]:
        """Symbols with an order still waiting, which therefore need price data."""
        query = select(s.OrderRow.symbol).where(s.OrderRow.status.in_([v.value for v in WORKING]))
        return set(self._session.scalars(query))

    def save_order(self, order: Order) -> None:
        values = dict(vars(order), role=order.role.value, status=order.status.value)
        self._session.merge(s.OrderRow(**values))
        self._session.flush()

    # -- overrides and annotations -----------------------------------------------------

    def overrides(self) -> dict[StrategyKey, dict[str, Any]]:
        found: dict[StrategyKey, dict[str, Any]] = {}
        query = select(s.OverrideRow).order_by(s.OverrideRow.name)
        for row in self._session.scalars(query):
            key = (row.strategy, row.symbol, row.timeframe)
            found.setdefault(key, {})[row.name] = json.loads(row.value)
        return found

    def set_override(self, key: StrategyKey, name: str, value: Any, at: datetime) -> None:
        strategy, symbol, timeframe = key
        self._session.merge(
            s.OverrideRow(
                strategy=strategy,
                symbol=symbol,
                timeframe=timeframe,
                name=name,
                value=json.dumps(value),
                updated_at=at,
            )
        )
        self._session.flush()

    def annotate(self, signal_id: str, kind: str, value: str, at: datetime) -> None:
        self._session.add(s.AnnotationRow(signal_id=signal_id, kind=kind, value=value, at=at))
        self._session.flush()

    def annotations(self, signal_id: str | None = None) -> list[Annotation]:
        query = select(s.AnnotationRow).order_by(s.AnnotationRow.id)
        if signal_id is not None:
            query = query.where(s.AnnotationRow.signal_id == signal_id)
        return [
            Annotation(r.signal_id, r.kind, r.value, r.at) for r in self._session.scalars(query)
        ]

    def signal_ids(self, prefix: str) -> list[str]:
        query = select(s.SignalRow.id).where(s.SignalRow.id.startswith(prefix, autoescape=True))
        return list(self._session.scalars(query.limit(5)))

    # -- control -----------------------------------------------------------------------

    def flag(self, name: str) -> bool:
        row = self._session.get(s.ControlRow, name)
        return row is not None and row.value == "on"

    def set_flag(self, name: str, on: bool, at: datetime) -> None:
        self._session.merge(s.ControlRow(name=name, value="on" if on else "off", updated_at=at))
        self._session.flush()


def _signal(row: s.SignalRow) -> Signal:
    return Signal(
        id=row.id,
        exchange=row.exchange,
        strategy=row.strategy,
        series=SeriesKey(row.symbol, Timeframe(row.timeframe)),
        candle_close_time=row.candle_close_time,
        direction=Direction(row.direction),
        entry=row.entry,
        stop=row.stop,
        targets=tuple(Decimal(t) for t in json.loads(row.targets)),
        valid_until=row.valid_until,
        tick_size=row.tick_size,
        reason=row.reason,
        checked_until=row.checked_until,
        status=SignalStatus(row.status),
        targets_hit=row.targets_hit,
        outcome=row.outcome,
        closed_at=row.closed_at,
    )


def _order(row: s.OrderRow) -> Order:
    values = {name: getattr(row, name) for name in Order.__dataclass_fields__}
    values["role"], values["status"] = Role(row.role), OrderStatus(row.status)
    return Order(**values)


def _message(row: s.MessageRow) -> Message:
    return Message(
        row.key,
        MessageKind(row.kind),
        row.text,
        MessageStatus(row.status),
        row.created_at,
        row.expires_at,
        row.signal_id,
        row.attempts,
    )


def _date(text: str | None) -> date | None:
    return None if text is None else date.fromisoformat(text)


def _time(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


def _lock(data: dict | None) -> Lock | None:
    if data is None:
        return None
    return Lock(date.fromisoformat(data["day"]), _time(data["at"]), data["confirmed"])


def _lock_data(lock: Lock | None) -> dict | None:
    if lock is None:
        return None
    return {"day": lock.day.isoformat(), "at": lock.at.isoformat(), "confirmed": lock.confirmed}
