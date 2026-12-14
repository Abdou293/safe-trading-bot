"""Orders of the optional paper and testnet execution.

Revision ID: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "orders",
        sa.Column("client_id", sa.String(40), primary_key=True),
        sa.Column("signal_id", sa.String(32), sa.ForeignKey("signals.id"), nullable=False),
        sa.Column("account", sa.String(64), nullable=False),
        sa.Column("venue", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("role", sa.String(8), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("qty", sa.String(64), nullable=False),
        sa.Column("price", sa.String(64)),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.Column("active_from", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("filled_qty", sa.String(64), nullable=False),
        sa.Column("avg_price", sa.String(64)),
        sa.Column("exchange_id", sa.String(64)),
    )
    op.create_index("ix_orders_signal_id", "orders", ["signal_id"])
    op.create_index("ix_orders_status", "orders", ["status"])


def downgrade() -> None:
    op.drop_table("orders")
