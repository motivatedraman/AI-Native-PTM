"""single active focus session

Revision ID: a2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-23

Focus sessions are a single global timer. Two active rows meant two timers
could write time to tasks and an older session could be overwritten in the
browser while remaining active on the server. Close any pre-existing
duplicates as abandoned, then enforce at most one active row with a partial
unique index (supported by both SQLite and PostgreSQL).
"""
from alembic import op
import sqlalchemy as sa

revision = 'a2b3c4d5e6f7'
down_revision = 'f1a2b3c4d5e6'
branch_labels = None
depends_on = None

INDEX_NAME = 'uq_focus_sessions_single_active'


def upgrade():
    conn = op.get_bind()
    conn.execute(sa.text("""
        UPDATE focus_sessions
        SET status = 'abandoned',
            ended_at = COALESCE(ended_at, CURRENT_TIMESTAMP),
            actual_minutes = COALESCE(actual_minutes, 0)
        WHERE status = 'active'
          AND id NOT IN (
              SELECT keep_id FROM (
                  SELECT MAX(id) AS keep_id
                  FROM focus_sessions
                  WHERE status = 'active'
                  GROUP BY status
              ) AS newest
          )
    """))
    existing_indexes = {
        idx["name"] for idx in sa.inspect(conn).get_indexes('focus_sessions')
    }
    if INDEX_NAME not in existing_indexes:
        op.create_index(
            INDEX_NAME,
            'focus_sessions',
            ['status'],
            unique=True,
            sqlite_where=sa.text("status = 'active'"),
            postgresql_where=sa.text("status = 'active'"),
        )


def downgrade():
    conn = op.get_bind()
    existing_indexes = {
        idx["name"] for idx in sa.inspect(conn).get_indexes('focus_sessions')
    }
    if INDEX_NAME in existing_indexes:
        op.drop_index(INDEX_NAME, table_name='focus_sessions')
