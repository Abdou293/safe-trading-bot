"""Signals, trades, risk state, journal, outbox and control flags.

Revision ID: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

DECIMAL = sa.String(64)
TIME = sa.String(32)


def column(name, kind, *args, nullable=False, **kwargs):
    return sa.Column(name, kind, *args, nullable=nullable, **kwargs)


def upgrade() -> None:
    op.create_table(
        "cursors",
        column("symbol", sa.String(64), primary_key=True),
        column("timeframe", sa.String(8), primary_key=True),
        column("last_close", TIME),
    )
    op.create_table(
        "signals",
        column("id", sa.String(32), primary_key=True),
        column("exchange", sa.String(32)),
        column("strategy", sa.String(64)),
        column("symbol", sa.String(64)),
        column("timeframe", sa.String(8)),
        column("candle_close_time", TIME),
        column("direction", sa.String(8)),
        column("entry", DECIMAL),
        column("stop", DECIMAL),
        column("targets", sa.Text),
        column("valid_until", TIME),
        column("tick_size", DECIMAL),
        column("reason", sa.Text),
        column("checked_until", TIME),
        column("status", sa.String(16)),
        column("targets_hit", sa.Integer),
        column("outcome", sa.String(32), nullable=True),
        column("closed_at", TIME, nullable=True),
    )
    op.create_index("ix_signals_status", "signals", ["status"])
    op.create_table(
        "trades",
        column("account", sa.String(64), primary_key=True),
        column("signal_id", sa.String(32), sa.ForeignKey("signals.id"), primary_key=True),
        column("planned_qty", DECIMAL),
        column("created_at", TIME),
        column("status", sa.String(16)),
        column("fill_qty", DECIMAL, nullable=True),
        column("fill_price", DECIMAL, nullable=True),
        column("filled_at", TIME, nullable=True),
    )
    op.create_table(
        "exits",
        column("id", sa.Integer, primary_key=True),
        column("account", sa.String(64)),
        column("signal_id", sa.String(32), sa.ForeignKey("signals.id")),
        column("qty", DECIMAL),
        column("price", DECIMAL),
        column("pnl", DECIMAL),
        column("at", TIME),
    )
    op.create_index("ix_exits_account", "exits", ["account"])
    op.create_table(
        "account_states",
        column("account", sa.String(64), primary_key=True),
        column("data", sa.Text),
    )
    op.create_table(
        "marks",
        column("symbol", sa.String(64), primary_key=True),
        column("price", DECIMAL),
        column("at", TIME),
    )
    op.create_table(
        "journal",
        column("id", sa.Integer, primary_key=True),
        column("key", sa.String(200)),
        column("at", TIME),
        column("action", sa.String(32)),
        column("reason", sa.Text),
        column("signal_id", sa.String(32), nullable=True),
        column("account", sa.String(64), nullable=True),
        column("strategy", sa.String(64), nullable=True),
        column("symbol", sa.String(64)),
        column("timeframe", sa.String(8), nullable=True),
        column("direction", sa.String(8), nullable=True),
        column("entry", DECIMAL, nullable=True),
        column("stop", DECIMAL, nullable=True),
        sa.UniqueConstraint("key"),
    )
    op.create_table(
        "messages",
        column("id", sa.Integer, primary_key=True),
        column("key", sa.String(200)),
        column("kind", sa.String(16)),
        column("text", sa.Text),
        column("status", sa.String(16)),
        column("created_at", TIME),
        column("updated_at", TIME),
        column("expires_at", TIME, nullable=True),
        column("signal_id", sa.String(32), nullable=True),
        column("attempts", sa.Integer),
        sa.UniqueConstraint("key"),
    )
    op.create_index("ix_messages_status", "messages", ["status"])
    op.create_table(
        "control",
        column("name", sa.String(32), primary_key=True),
        column("value", sa.String(64)),
        column("updated_at", TIME),
    )


def downgrade() -> None:
    for table in (
        "control",
        "messages",
        "journal",
        "marks",
        "account_states",
        "exits",
        "trades",
        "signals",
        "cursors",
    ):
        op.drop_table(table)
