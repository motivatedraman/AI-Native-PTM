#!/usr/bin/env python3
"""Database seed script for AI-Native Personal Task Manager.
Initializes default settings, projects, and tags if not already present.
"""
import os
import sys

# Ensure root is on path
_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

from sqlalchemy.orm import Session
from backend.app.database import engine, Base, SessionLocal
from backend.app.models import (
    Project, Tag, Subtask, ActivityLog, Task,
    TaskDependency, UserSettings, FocusSession
)


def seed():
    print("==> Initializing and verifying database schema...")
    Base.metadata.create_all(bind=engine)

    # Check missing columns
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing_tables = inspector.get_table_names()
        is_sqlite = str(engine.url).startswith("sqlite")

        column_migrations = {
            "tasks": [
                ("spent_minutes", "INTEGER DEFAULT 0 NOT NULL", "INTEGER DEFAULT 0"),
            ],
            "user_settings": [
                ("daily_chunks", "JSON", "JSON"),
            ],
        }
        sync_tables = [
            "projects", "tags", "tasks", "subtasks",
            "task_dependencies", "focus_sessions", "user_settings",
        ]
        for table_name in sync_tables:
            column_migrations.setdefault(table_name, []).extend([
                ("sync_id", "VARCHAR(36)", "VARCHAR(36)"),
                ("version", "INTEGER DEFAULT 1 NOT NULL", "INTEGER DEFAULT 1 NOT NULL"),
                ("deleted_at", "TIMESTAMP", "TIMESTAMPTZ"),
            ])

        import uuid

        with engine.connect() as conn:
            for table_name, cols in column_migrations.items():
                if table_name in existing_tables:
                    existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
                    for col_name, sqlite_type, pg_type in cols:
                        if col_name not in existing_cols:
                            col_type = sqlite_type if is_sqlite else pg_type
                            conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))
                            conn.commit()
                            print(f"[Seed] Added missing column: {table_name}.{col_name}")
            for table_name in sync_tables:
                if table_name not in existing_tables:
                    continue
                rows = conn.execute(text(
                    f"SELECT id FROM {table_name} WHERE sync_id IS NULL"
                )).fetchall()
                for (row_id,) in rows:
                    conn.execute(
                        text(f"UPDATE {table_name} SET sync_id = :sid WHERE id = :id"),
                        {"sid": str(uuid.uuid4()), "id": row_id},
                    )
                conn.commit()
    except Exception as ex:
        print(f"[Seed] Warning during column verification: {ex}")

    db: Session = SessionLocal()
    try:
        # 1. Default User Settings
        settings = db.query(UserSettings).filter(UserSettings.user_key == "default").first()
        if not settings:
            settings = UserSettings(
                user_key="default",
                available_start_hour=6,
                available_end_hour=22,
                timezone="Asia/Kathmandu",
            )
            db.add(settings)
            print("[Seed] Created default user settings.")

        # 2. Default Tags
        default_tags = [
            ("Homework", "#3b82f6"),
            ("Coding", "#10b981"),
            ("Work", "#f59e0b"),
            ("Shopping", "#ec4899"),
            ("Health", "#8b5cf6"),
            ("Urgent", "#ef4444"),
            ("Reading", "#06b6d4"),
        ]
        for tag_name, color in default_tags:
            tag = db.query(Tag).filter(Tag.name.ilike(tag_name)).first()
            if not tag:
                db.add(Tag(name=tag_name, color=color))
                print(f"[Seed] Created tag: {tag_name}")

        # 3. Default Projects
        # Course-specific seeds (DBMS, Computer Networks, Operating Systems)
        # were left over from the University view that has since been removed.
        default_projects = [
            ("University", "Coursework, lectures, exams", "#5b7c99", "University"),
            ("Personal", "Life admin, errands, health", "#4a9d8f", "Personal"),
            ("Bookwriting", "Manuscript, drafts, research", "#b08050", "Project"),
        ]
        for proj_name, desc, color, cat in default_projects:
            proj = db.query(Project).filter(Project.name.ilike(proj_name)).first()
            if not proj:
                db.add(Project(name=proj_name, description=desc, color=color, category=cat))
                print(f"[Seed] Created project: {proj_name}")

        db.commit()
        print("[Seed] Database seed completed successfully.")

    except Exception as e:
        db.rollback()
        print(f"[Seed] Error during seeding: {e}")
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    seed()
