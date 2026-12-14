"""Database tables. Portable between SQLite and PostgreSQL.

Decimals and UTC times are stored as text: SQLite has no exact decimal type and drops
time zones.
"""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class DecimalText(TypeDecorator):
    impl = String(64)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else str(Decimal(value))

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


class UtcText(TypeDecorator):
    """Fixed-width ISO 8601 in UTC, so text order equals time order."""

    impl = String(32)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime")
        return value.astimezone(UTC).isoformat(timespec="microseconds")

    def process_result_value(self, value, dialect):
        return None if value is None else datetime.fromisoformat(value)


class Base(DeclarativeBase):
    pass


class CursorRow(Base):
    __tablename__ = "cursors"
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(8), primary_key=True)
    last_close: Mapped[datetime] = mapped_column(UtcText)


class SignalRow(Base):
    __tablename__ = "signals"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(32))
    strategy: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(64))
    timeframe: Mapped[str] = mapped_column(String(8))
    candle_close_time: Mapped[datetime] = mapped_column(UtcText)
    direction: Mapped[str] = mapped_column(String(8))
    entry: Mapped[Decimal] = mapped_column(DecimalText)
    stop: Mapped[Decimal] = mapped_column(DecimalText)
    targets: Mapped[str] = mapped_column(Text)  # JSON list of decimal strings
    valid_until: Mapped[datetime] = mapped_column(UtcText)
    tick_size: Mapped[Decimal] = mapped_column(DecimalText)
    reason: Mapped[str] = mapped_column(Text)
    checked_until: Mapped[datetime] = mapped_column(UtcText)
    status: Mapped[str] = mapped_column(String(16), index=True)
    targets_hit: Mapped[int]
    outcome: Mapped[str | None] = mapped_column(String(32))
    closed_at: Mapped[datetime | None] = mapped_column(UtcText)


class TradeRow(Base):
    __tablename__ = "trades"
    account: Mapped[str] = mapped_column(String(64), primary_key=True)
    signal_id: Mapped[str] = mapped_column(ForeignKey("signals.id"), primary_key=True)
    planned_qty: Mapped[Decimal] = mapped_column(DecimalText)
    created_at: Mapped[datetime] = mapped_column(UtcText)
    status: Mapped[str] = mapped_column(String(16))
    fill_qty: Mapped[Decimal | None] = mapped_column(DecimalText)
    fill_price: Mapped[Decimal | None] = mapped_column(DecimalText)
    filled_at: Mapped[datetime | None] = mapped_column(UtcText)


class ExitRow(Base):
    __tablename__ = "exits"
    id: Mapped[int] = mapped_column(primary_key=True)
    account: Mapped[str] = mapped_column(String(64), index=True)
    signal_id: Mapped[str] = mapped_column(ForeignKey("signals.id"))
    qty: Mapped[Decimal] = mapped_column(DecimalText)
    price: Mapped[Decimal] = mapped_column(DecimalText)
    pnl: Mapped[Decimal] = mapped_column(DecimalText)
    at: Mapped[datetime] = mapped_column(UtcText)


class AccountStateRow(Base):
    __tablename__ = "account_states"
    account: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[str] = mapped_column(Text)  # JSON


class MarkRow(Base):
    __tablename__ = "marks"
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    price: Mapped[Decimal] = mapped_column(DecimalText)
    at: Mapped[datetime] = mapped_column(UtcText)


class JournalRow(Base):
    """Every signal taken, held back or blocked, and why. Health problems too."""

    __tablename__ = "journal"
    __table_args__ = (UniqueConstraint("key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200))
    at: Mapped[datetime] = mapped_column(UtcText)
    action: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    signal_id: Mapped[str | None] = mapped_column(String(32))
    account: Mapped[str | None] = mapped_column(String(64))
    strategy: Mapped[str | None] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(64))
    timeframe: Mapped[str | None] = mapped_column(String(8))
    direction: Mapped[str | None] = mapped_column(String(8))
    entry: Mapped[Decimal | None] = mapped_column(DecimalText)
    stop: Mapped[Decimal | None] = mapped_column(DecimalText)


class MessageRow(Base):
    """Outbox: a message is written with the change that caused it, then delivered."""

    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), index=True)
    created_at: Mapped[datetime] = mapped_column(UtcText)
    updated_at: Mapped[datetime] = mapped_column(UtcText)
    expires_at: Mapped[datetime | None] = mapped_column(UtcText)
    signal_id: Mapped[str | None] = mapped_column(String(32))
    attempts: Mapped[int]


class ControlRow(Base):
    __tablename__ = "control"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(UtcText)


class OverrideRow(Base):
    """A setting changed at run time. It wins over the configuration file."""

    __tablename__ = "overrides"
    strategy: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)  # JSON
    updated_at: Mapped[datetime] = mapped_column(UtcText)


class OrderRow(Base):
    """A paper or testnet order. The client ID makes sending it idempotent."""

    __tablename__ = "orders"
    client_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    signal_id: Mapped[str] = mapped_column(ForeignKey("signals.id"), index=True)
    account: Mapped[str] = mapped_column(String(64))
    venue: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(4))
    qty: Mapped[Decimal] = mapped_column(DecimalText)
    price: Mapped[Decimal | None] = mapped_column(DecimalText)
    created_at: Mapped[datetime] = mapped_column(UtcText)
    updated_at: Mapped[datetime] = mapped_column(UtcText)
    active_from: Mapped[datetime] = mapped_column(UtcText)
    status: Mapped[str] = mapped_column(String(16), index=True)
    filled_qty: Mapped[Decimal] = mapped_column(DecimalText)
    avg_price: Mapped[Decimal | None] = mapped_column(DecimalText)
    exchange_id: Mapped[str | None] = mapped_column(String(64))


class AnnotationRow(Base):
    """A note or screenshot the user attached to a signal."""

    __tablename__ = "annotations"
    id: Mapped[int] = mapped_column(primary_key=True)
    signal_id: Mapped[str] = mapped_column(ForeignKey("signals.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # note | screenshot
    value: Mapped[str] = mapped_column(Text)  # the text, or a local file path
    at: Mapped[datetime] = mapped_column(UtcText)
