"""add sync operations idempotency table

Revision ID: c3d4e5f6a7b8
Revises: b1c2d3e4f5a6
Create Date: 2026-12-25

Stores the response for every processed push operation keyed by the client's
operation id so retries never apply a mutation twice.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b1c2d3e4f5a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sync_operations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("op_id", sa.String(length=128), nullable=False),
        sa.Column("device_id", sa.String(length=128), nullable=True),
        sa.Column("entity", sa.String(length=32), nullable=False),
        sa.Column("sync_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("response", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_sync_operations_op_id", "sync_operations", ["op_id"], unique=True
    )
    op.create_index(
        "ix_sync_operations_created_at", "sync_operations", ["created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_sync_operations_created_at", table_name="sync_operations")
    op.drop_index("ix_sync_operations_op_id", table_name="sync_operations")
    op.drop_table("sync_operations")
