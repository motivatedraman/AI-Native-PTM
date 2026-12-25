"""add sync ids, versions, and tombstones

Revision ID: b1c2d3e4f5a6
Revises: a2b3c4d5e6f7
Create Date: 2026-12-25

Every offline-syncable table gets a stable UUID ``sync_id``, a server
``version`` for conflict detection, and a nullable ``deleted_at`` tombstone.
Existing rows are backfilled with fresh UUIDs. Deletes become soft deletes,
so active-only uniqueness for project/tag names and user settings is enforced
with partial unique indexes instead of table-level UNIQUE constraints.
"""
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa


revision: str = "b1c2d3e4f5a6"
down_revision: Union[str, Sequence[str], None] = "a2b3c4d5e6f7"
branch_labels = None
depends_on = None

SYNC_TABLES = [
    "projects",
    "tags",
    "tasks",
    "subtasks",
    "task_dependencies",
    "focus_sessions",
    "user_settings",
]
ACTIVE_UNIQUE = {
    "projects": ("name", "uq_projects_name_active", "projects_name_key"),
    "tags": ("name", "uq_tags_name_active", "tags_name_key"),
    "user_settings": ("user_key", "uq_user_settings_user_key_active", "user_settings_user_key_key"),
}
ACTIVE_WHERE = "deleted_at IS NULL"
FOCUS_INDEX = "uq_focus_sessions_single_active"
FOCUS_WHERE_NEW = "status = 'active' AND deleted_at IS NULL"
FOCUS_WHERE_OLD = "status = 'active'"


def _index_names(conn, table):
    return {idx["name"] for idx in sa.inspect(conn).get_indexes(table)}


def _has_unique_on(conn, table, column):
    for uc in sa.inspect(conn).get_unique_constraints(table):
        if uc.get("column_names") == [column]:
            return True
    return False


def _focus_index_exists(conn):
    return FOCUS_INDEX in _index_names(conn, "focus_sessions")


def upgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == "sqlite"

    # 1. Add nullable columns and backfill before tightening NOT NULL.
    for table in SYNC_TABLES:
        op.add_column(table, sa.Column("sync_id", sa.String(length=36), nullable=True))
        op.add_column(
            table,
            sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        )
        op.add_column(table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))

    for table in SYNC_TABLES:
        rows = conn.execute(sa.text(f"SELECT id FROM {table}")).fetchall()
        for (row_id,) in rows:
            conn.execute(
                sa.text(f"UPDATE {table} SET sync_id = :sid WHERE id = :id"),
                {"sid": str(uuid.uuid4()), "id": row_id},
            )

    # 2. Enforce NOT NULL / unique sync_id and active-only uniqueness.
    for table in SYNC_TABLES:
        indexes = _index_names(conn, table)
        has_unique = table in ACTIVE_UNIQUE and _has_unique_on(conn, table, ACTIVE_UNIQUE[table][0])

        if is_sqlite:
            with op.batch_alter_table(
                table,
                naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
            ) as batch_op:
                batch_op.alter_column(
                    "sync_id", existing_type=sa.String(length=36), nullable=False
                )
                if f"ix_{table}_sync_id" not in indexes:
                    batch_op.create_index(f"ix_{table}_sync_id", ["sync_id"], unique=True)
                if f"ix_{table}_deleted_at" not in indexes:
                    batch_op.create_index(f"ix_{table}_deleted_at", ["deleted_at"])
                if table in ACTIVE_UNIQUE:
                    column, active_index, _ = ACTIVE_UNIQUE[table]
                    if has_unique:
                        batch_op.drop_constraint(
                            f"uq_{table}_{column}", type_="unique"
                        )
                    if active_index not in indexes:
                        batch_op.create_index(
                            active_index,
                            [column],
                            unique=True,
                            sqlite_where=sa.text(ACTIVE_WHERE),
                        )
        else:
            op.alter_column(
                table, "sync_id", existing_type=sa.String(length=36), nullable=False
            )
            if f"ix_{table}_sync_id" not in indexes:
                op.create_index(f"ix_{table}_sync_id", table, ["sync_id"], unique=True)
            if f"ix_{table}_deleted_at" not in indexes:
                op.create_index(f"ix_{table}_deleted_at", table, ["deleted_at"])
            if table in ACTIVE_UNIQUE:
                column, active_index, old_constraint = ACTIVE_UNIQUE[table]
                if has_unique:
                    op.drop_constraint(old_constraint, table, type_="unique")
                if active_index not in indexes:
                    op.create_index(
                        active_index,
                        table,
                        [column],
                        unique=True,
                        postgresql_where=sa.text(ACTIVE_WHERE),
                    )

    # 3. A tombstoned active focus session must not block a new active one.
    if _focus_index_exists(conn):
        op.drop_index(FOCUS_INDEX, table_name="focus_sessions")
    op.create_index(
        FOCUS_INDEX,
        "focus_sessions",
        ["status"],
        unique=True,
        sqlite_where=sa.text(FOCUS_WHERE_NEW),
        postgresql_where=sa.text(FOCUS_WHERE_NEW),
    )


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == "sqlite"

    if _focus_index_exists(conn):
        op.drop_index(FOCUS_INDEX, table_name="focus_sessions")

    for table in SYNC_TABLES:
        indexes = _index_names(conn, table)
        if is_sqlite:
            with op.batch_alter_table(
                table,
                naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
            ) as batch_op:
                if table in ACTIVE_UNIQUE:
                    column, active_index, _ = ACTIVE_UNIQUE[table]
                    if active_index in indexes:
                        batch_op.drop_index(active_index)
                    batch_op.create_unique_constraint(
                        f"uq_{table}_{column}", [column]
                    )
                if f"ix_{table}_deleted_at" in indexes:
                    batch_op.drop_index(f"ix_{table}_deleted_at")
                if f"ix_{table}_sync_id" in indexes:
                    batch_op.drop_index(f"ix_{table}_sync_id")
                batch_op.drop_column("deleted_at")
                batch_op.drop_column("version")
                batch_op.drop_column("sync_id")
        else:
            if table in ACTIVE_UNIQUE:
                column, active_index, old_constraint = ACTIVE_UNIQUE[table]
                if active_index in indexes:
                    op.drop_index(active_index, table_name=table)
                op.create_unique_constraint(old_constraint, table, [column])
            if f"ix_{table}_deleted_at" in indexes:
                op.drop_index(f"ix_{table}_deleted_at", table_name=table)
            if f"ix_{table}_sync_id" in indexes:
                op.drop_index(f"ix_{table}_sync_id", table_name=table)
            op.drop_column(table, "deleted_at")
            op.drop_column(table, "version")
            op.drop_column(table, "sync_id")

    op.create_index(
        FOCUS_INDEX,
        "focus_sessions",
        ["status"],
        unique=True,
        sqlite_where=sa.text(FOCUS_WHERE_OLD),
        postgresql_where=sa.text(FOCUS_WHERE_OLD),
    )
