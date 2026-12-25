#!/usr/bin/env python3
"""Regression tests for the audit fixes.

Runs against an isolated SQLite database via FastAPI's TestClient. Covers
the behaviours that were previously untested: auth config/login hardening,
task validation and filter counts, context-resolver time chunks/siblings,
focus single-active/atomic end, daily-log query bounds, due-date search
normalisation, quote cache eviction, and migration script table metadata.

Run: backend/.venv/bin/python backend/tests/regression_test.py
"""
import asyncio
import importlib.util
import os
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

_TMP_DB = "/tmp/nexus_regression_test.db"
if os.path.exists(_TMP_DB):
    os.remove(_TMP_DB)

# Deterministic isolated settings, set before importing the app.
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP_DB}"
os.environ["AUTH_USERNAME"] = "tester"
os.environ["AUTH_PASSWORD"] = "regression-password-123"
os.environ["JWT_SECRET"] = "regression-jwt-secret-that-is-longer-than-32-chars"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, text  # noqa: E402

from backend.app.config import settings  # noqa: E402
from backend.app.database import Base, SessionLocal, engine  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.services.context_resolver import ContextResolver  # noqa: E402
from backend.app.services.npt import NPT, today_npt  # noqa: E402
from backend.app.routers import quote as quote_router  # noqa: E402

passes = 0
failures = []


def check(name: str, cond: bool, detail: str = ""):
    global passes
    if cond:
        passes += 1
        print(f"  PASS  {name}")
    else:
        failures.append((name, detail))
        print(f"  FAIL  {name}  -- {detail}")


def section(title: str):
    print(f"\n=== {title} ===")


def raises_runtime(fn) -> bool:
    try:
        fn()
    except RuntimeError:
        return True
    return False


# ---------------------------------------------------------------- Config validation
section("Auth/AI config validation")

old_pw_env = os.environ.pop("AUTH_PASSWORD", None)
old_pw_attr = settings.AUTH_PASSWORD
try:
    settings.AUTH_PASSWORD = "admin123"
    check("weak default password rejected", raises_runtime(settings.validate_auth_config))
    settings.AUTH_PASSWORD = "replace-me"
    check("placeholder password rejected", raises_runtime(settings.validate_auth_config))
finally:
    settings.AUTH_PASSWORD = old_pw_attr
    if old_pw_env is not None:
        os.environ["AUTH_PASSWORD"] = old_pw_env

old_jwt_env = os.environ.pop("JWT_SECRET", None)
old_jwt_attr = settings.JWT_SECRET
try:
    settings.JWT_SECRET = "super-secret-jwt-key-nexus-os-secure-production-32-chars-long"
    check("published example JWT secret rejected", raises_runtime(settings.validate_auth_config))
    settings.JWT_SECRET = "short"
    check("short JWT secret rejected", raises_runtime(settings.validate_auth_config))
finally:
    settings.JWT_SECRET = old_jwt_attr
    if old_jwt_env is not None:
        os.environ["JWT_SECRET"] = old_jwt_env

check("strong auth config accepted", not raises_runtime(settings.validate_auth_config))

old_provider = os.environ.get("AI_PROVIDER")
try:
    os.environ["AI_PROVIDER"] = "anthropic"
    check("unsupported AI provider rejected", raises_runtime(settings.get_ai_provider))
finally:
    if old_provider is None:
        os.environ.pop("AI_PROVIDER", None)
    else:
        os.environ["AI_PROVIDER"] = old_provider


with TestClient(app) as client:
    # ------------------------------------------------------------ Auth
    section("Auth endpoints")
    r = client.post("/api/auth/login", json={"username": "tester", "password": "wrong"})
    check("wrong password -> 401", r.status_code == 401, f"got {r.status_code}")
    check(
        "login error is generic",
        r.json().get("detail") == "Incorrect username or password",
        str(r.json()),
    )
    r = client.post(
        "/api/auth/login",
        json={"username": "TESTER", "password": "regression-password-123"},
    )
    check("case-insensitive login -> 200", r.status_code == 200, f"got {r.status_code}: {r.text[:200]}")
    token = r.json().get("access_token", "") if r.status_code == 200 else ""
    client.headers.update({"Authorization": f"Bearer {token}"})

    # ------------------------------------------------------------ Task validation
    section("Task validation")
    for label, payload in [
        ("empty title", {"title": "   "}),
        ("invalid status", {"title": "bad status", "status": "bogus"}),
        ("invalid priority", {"title": "bad priority", "priority": "bogus"}),
        ("zero estimated minutes", {"title": "bad minutes", "estimated_minutes": 0}),
    ]:
        r = client.post("/api/tasks", json=payload)
        check(f"{label} -> 422", r.status_code == 422, f"got {r.status_code}: {r.text[:200]}")

    r = client.post("/api/tasks", json={"title": "missing project", "project_id": 999999})
    check("missing project -> 400", r.status_code == 400, f"got {r.status_code}")

    r = client.post("/api/tasks", json={"title": "missing parent", "parent_task_id": 999999})
    check("missing parent -> 400", r.status_code == 400, f"got {r.status_code}")

    r = client.post("/api/tasks", json={"title": "missing tag", "tag_ids": [999999]})
    check("missing tag -> 400", r.status_code == 400, f"got {r.status_code}")

    pa = client.post("/api/projects", json={"name": "Regression Project A"}).json()
    pb = client.post("/api/projects", json={"name": "Regression Project B"}).json()

    # Offset task ids from project ids so the sibling-query regression is real.
    client.post("/api/tasks", json={"title": "Offset task"})
    p1 = client.post(
        "/api/tasks",
        json={"title": "Parent task", "project_id": pa["id"]},
    ).json()
    p2 = client.post(
        "/api/tasks",
        json={"title": "Child task", "parent_task_id": p1["id"], "project_id": pa["id"]},
    ).json()
    other = client.post(
        "/api/tasks",
        json={"title": "Other project task", "project_id": pb["id"]},
    ).json()

    r = client.patch(f"/api/tasks/{p1['id']}", json={"parent_task_id": p1["id"]})
    check("self parent -> 400", r.status_code == 400, f"got {r.status_code}")
    r = client.patch(f"/api/tasks/{p1['id']}", json={"parent_task_id": p2["id"]})
    check("parent cycle -> 400", r.status_code == 400, f"got {r.status_code}")
    r = client.patch(f"/api/tasks/{p1['id']}", json={"project_id": 999999})
    check("patch missing project -> 400", r.status_code == 400, f"got {r.status_code}")
    r = client.patch(f"/api/tasks/{p1['id']}", json={"tag_ids": [999999]})
    check("patch missing tag -> 400", r.status_code == 400, f"got {r.status_code}")

    # ------------------------------------------------------------ Task filter counts
    section("Task list vs /count filters")
    tag = client.post("/api/tags", json={"name": "RegressionTag"}).json()
    marked = client.post(
        "/api/tasks",
        json={
            "title": "RegressionMarker urgent planned",
            "status": "planned",
            "priority": "urgent",
            "category": "Work",
            "project_id": pa["id"],
            "tag_ids": [tag["id"]],
        },
    ).json()
    client.post(
        "/api/tasks",
        json={
            "title": "RegressionMarker low inbox",
            "status": "inbox",
            "priority": "low",
            "category": "Personal",
        },
    )

    def check_count(label: str, params: dict):
        list_params = dict(params, limit=5000)
        lr = client.get("/api/tasks", params=list_params)
        cr = client.get("/api/tasks/count", params=params)
        if lr.status_code != 200 or cr.status_code != 200:
            check(label, False, f"list={lr.status_code} count={cr.status_code}")
            return
        check(
            label,
            cr.json().get("total") == len(lr.json()),
            f"count={cr.json().get('total')} list={len(lr.json())}",
        )

    check_count("count respects priority", {"priority": "urgent"})
    check_count("count respects category", {"category": "Work"})
    check_count("count respects project", {"project_id": pa["id"]})
    check_count("count respects tag", {"tag": "RegressionTag"})
    check_count("count respects search", {"search": "RegressionMarker"})
    check_count(
        "count respects combined filters",
        {
            "status": "planned",
            "priority": "urgent",
            "category": "Work",
            "project_id": pa["id"],
            "tag": "RegressionTag",
            "search": "RegressionMarker",
        },
    )

    # ------------------------------------------------------------ Context resolver
    section("Context resolver")
    db = SessionLocal()
    try:
        resolver = ContextResolver(db)
        ctx = resolver.get_task_context(p1["id"])
        sibling_ids = {t["id"] for t in ctx.get("sibling_tasks", [])}
        check("siblings include same-project task", p2["id"] in sibling_ids, str(sibling_ids))
        check("siblings exclude other-project task", other["id"] not in sibling_ids, str(sibling_ids))

        resolver.now_npt = datetime(2026, 1, 1, 23, 0, tzinfo=NPT)
        resolver.user_settings.daily_chunks = [{"start": "09:00", "end": "10:00"}]
        db.commit()
        day_ctx = resolver.get_today_context()
        check("no active chunks returned after hours", day_ctx["daily_chunks"] == [], str(day_ctx["daily_chunks"]))
        check(
            "available minutes zero after hours",
            day_ctx["total_available_minutes"] == 0,
            str(day_ctx["total_available_minutes"]),
        )
        resolver.user_settings.daily_chunks = None
        db.commit()
    finally:
        db.close()

    # ------------------------------------------------------------ Focus sessions
    section("Focus sessions")
    focus_task = client.post(
        "/api/tasks",
        json={"title": "Focus task", "estimated_minutes": 25},
    ).json()
    r = client.post(
        "/api/focus/sessions",
        json={"task_id": focus_task["id"], "planned_minutes": 25},
    )
    check("start first focus session -> 201", r.status_code == 201, f"got {r.status_code}: {r.text[:200]}")
    sid = r.json().get("id") if r.status_code == 201 else None

    r = client.post(
        "/api/focus/sessions",
        json={"task_id": focus_task["id"], "planned_minutes": 10},
    )
    check("overlapping focus session -> 409", r.status_code == 409, f"got {r.status_code}")

    if sid:
        r = client.patch(
            f"/api/focus/sessions/{sid}",
            json={"actual_minutes": 10, "status": "completed"},
        )
        check("end focus session -> 200", r.status_code == 200, f"got {r.status_code}: {r.text[:200]}")
        spent = client.get(f"/api/tasks/{focus_task['id']}").json().get("spent_minutes")
        check("focus minutes logged once", spent == 10, f"spent={spent}")

        r = client.patch(
            f"/api/focus/sessions/{sid}",
            json={"actual_minutes": 10, "status": "completed"},
        )
        check("second end rejected -> 400", r.status_code == 400, f"got {r.status_code}")
        spent = client.get(f"/api/tasks/{focus_task['id']}").json().get("spent_minutes")
        check("double end does not double count", spent == 10, f"spent={spent}")

        r = client.post("/api/focus/sessions", json={"planned_minutes": 5})
        check("new session after end -> 201", r.status_code == 201, f"got {r.status_code}")
        if r.status_code == 201:
            client.patch(
                f"/api/focus/sessions/{r.json()['id']}",
                json={"actual_minutes": 0, "status": "abandoned"},
            )

    # ------------------------------------------------------------ Sync metadata and tombstones
    section("Sync metadata and tombstones")
    settings_before = client.get("/api/settings").json()
    check(
        "settings exposes sync metadata",
        bool(settings_before.get("sync_id")) and settings_before.get("version", 0) >= 1,
        str(settings_before),
    )
    settings_after = client.patch("/api/settings", json={"timezone": "Asia/Kathmandu"}).json()
    check(
        "settings patch increments version",
        settings_after.get("version") == settings_before["version"] + 1,
        f"{settings_before.get('version')} -> {settings_after.get('version')}",
    )

    sync_project = client.post("/api/projects", json={"name": "Sync Tombstone Project"}).json()
    sync_tag = client.post("/api/tags", json={"name": "SyncTombstoneTag"}).json()
    check(
        "project response exposes sync metadata",
        bool(sync_project.get("sync_id")) and sync_project.get("version") == 1,
        str(sync_project),
    )
    check(
        "tag response exposes sync metadata",
        bool(sync_tag.get("sync_id")) and sync_tag.get("version") == 1,
        str(sync_tag),
    )

    victim = client.post(
        "/api/tasks",
        json={
            "title": "Victim task",
            "project_id": sync_project["id"],
            "tag_ids": [sync_tag["id"]],
            "initial_subtasks": ["Victim sub one", "Victim sub two"],
        },
    ).json()
    check(
        "task response exposes sync metadata",
        bool(victim.get("sync_id")) and victim.get("version") == 1 and victim.get("deleted_at") is None,
        str(victim),
    )
    check(
        "subtask response exposes sync metadata",
        bool(victim.get("subtasks"))
        and all(s.get("sync_id") and s.get("version") == 1 for s in victim["subtasks"]),
        str(victim.get("subtasks")),
    )
    victim_version = victim["version"]
    victim_patched = client.patch(
        f"/api/tasks/{victim['id']}", json={"title": "Victim task edited"}
    ).json()
    check(
        "task patch increments version once",
        victim_patched.get("version") == victim_version + 1,
        f"{victim_version} -> {victim_patched.get('version')}",
    )

    child = client.post(
        "/api/tasks", json={"title": "Victim child", "parent_task_id": victim["id"]}
    ).json()
    blocker = client.post("/api/tasks", json={"title": "Victim blocker"}).json()
    dependent = client.post("/api/tasks", json={"title": "Victim dependent"}).json()
    r = client.post(
        f"/api/tasks/{victim['id']}/dependencies",
        json={"depends_on_id": blocker["id"]},
    )
    check("victim dependency created -> 201", r.status_code == 201, f"got {r.status_code}: {r.text[:200]}")
    dep_out_id = r.json().get("id") if r.status_code == 201 else None
    r = client.post(
        f"/api/tasks/{dependent['id']}/dependencies",
        json={"depends_on_id": victim["id"]},
    )
    check("dependent-on-victim dependency created -> 201", r.status_code == 201, f"got {r.status_code}: {r.text[:200]}")
    dep_in_id = r.json().get("id") if r.status_code == 201 else None

    fs = client.post(
        "/api/focus/sessions", json={"task_id": victim["id"], "planned_minutes": 5}
    )
    check("focus session bound to victim -> 201", fs.status_code == 201, f"got {fs.status_code}: {fs.text[:200]}")
    fs_id = fs.json().get("id") if fs.status_code == 201 else None
    victim_version_before_delete = client.get(f"/api/tasks/{victim['id']}").json().get("version")

    r = client.delete(f"/api/tasks/{victim['id']}")
    check("delete task with relations -> 204", r.status_code == 204, f"got {r.status_code}: {r.text[:200]}")
    check(
        "deleted task -> 404",
        client.get(f"/api/tasks/{victim['id']}").status_code == 404,
    )
    check(
        "second task delete -> 404",
        client.delete(f"/api/tasks/{victim['id']}").status_code == 404,
    )
    listed = client.get("/api/tasks", params={"limit": 5000}).json()
    check("deleted task excluded from list", all(t["id"] != victim["id"] for t in listed))
    matching_count = client.get(
        "/api/tasks/count", params={"search": "Victim task edited"}
    ).json().get("total")
    check("deleted task excluded from count", matching_count == 0, f"count={matching_count}")
    child_after = client.get(f"/api/tasks/{child['id']}").json()
    check(
        "deleting task unlinks child",
        child_after.get("parent_task_id") is None,
        str(child_after.get("parent_task_id")),
    )

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT sync_id, version, deleted_at FROM tasks WHERE id = :id"),
            {"id": victim["id"]},
        ).mappings().first()
        check(
            "task delete is a tombstone",
            row is not None
            and row["deleted_at"] is not None
            and row["sync_id"] == victim["sync_id"]
            and row["version"] == victim_version_before_delete + 1,
            str(dict(row)) if row else "missing",
        )
        sub_rows = conn.execute(
            text("SELECT deleted_at, version FROM subtasks WHERE task_id = :id"),
            {"id": victim["id"]},
        ).all()
        check(
            "task subtasks tombstoned",
            len(sub_rows) == 2 and all(d is not None and v == 2 for d, v in sub_rows),
            str(sub_rows),
        )
        joins = conn.execute(
            text("SELECT COUNT(*) FROM task_tags WHERE task_id = :id"),
            {"id": victim["id"]},
        ).scalar()
        check("task tag joins cleared", joins == 0, f"joins={joins}")
        dep_rows = conn.execute(
            text("SELECT deleted_at FROM task_dependencies WHERE id IN (:a, :b)"),
            {"a": dep_out_id, "b": dep_in_id},
        ).all()
        check(
            "task dependencies tombstoned",
            len(dep_rows) == 2 and all(d is not None for (d,) in dep_rows),
            str(dep_rows),
        )
        fs_row = conn.execute(
            text("SELECT task_id, version FROM focus_sessions WHERE id = :id"),
            {"id": fs_id},
        ).mappings().first()
        check(
            "focus session unlinked from deleted task",
            fs_row is not None and fs_row["task_id"] is None and fs_row["version"] == 2,
            str(dict(fs_row)) if fs_row else "missing",
        )

    deps_list = client.get(f"/api/tasks/{dependent['id']}/dependencies").json()
    check("tombstoned dependency excluded from list", deps_list == [], str(deps_list))
    r = client.post(
        f"/api/tasks/{dependent['id']}/dependencies",
        json={"depends_on_id": victim["id"]},
    )
    check("dependency on deleted task -> 404", r.status_code == 404, f"got {r.status_code}")

    r = client.post(
        f"/api/tasks/{dependent['id']}/dependencies",
        json={"depends_on_id": blocker["id"]},
    )
    check("dependency can be added after prior tombstone", r.status_code == 201, f"got {r.status_code}: {r.text[:200]}")
    if r.status_code == 201:
        dep_new_id = r.json()["id"]
        r = client.delete(f"/api/tasks/{dependent['id']}/dependencies/{dep_new_id}")
        check("delete dependency -> 204", r.status_code == 204, f"got {r.status_code}")
        with engine.connect() as conn:
            drow = conn.execute(
                text("SELECT deleted_at, version FROM task_dependencies WHERE id = :id"),
                {"id": dep_new_id},
            ).mappings().first()
            check(
                "dependency delete is a tombstone",
                drow is not None and drow["deleted_at"] is not None and drow["version"] == 2,
                str(dict(drow)) if drow else "missing",
            )
        r = client.post(
            f"/api/tasks/{dependent['id']}/dependencies",
            json={"depends_on_id": blocker["id"]},
        )
        check("dependency can be re-added after delete", r.status_code == 201, f"got {r.status_code}: {r.text[:200]}")
        if r.status_code == 201:
            client.delete(f"/api/tasks/{dependent['id']}/dependencies/{r.json()['id']}")

    if fs_id is not None:
        client.patch(
            f"/api/focus/sessions/{fs_id}",
            json={"actual_minutes": 0, "status": "abandoned"},
        )

    subtask_host = client.post(
        "/api/tasks",
        json={"title": "Subtask tombstone host", "initial_subtasks": ["Delete me"]},
    ).json()
    subtask = subtask_host["subtasks"][0]
    r = client.delete(f"/api/tasks/{subtask_host['id']}/subtasks/{subtask['id']}")
    check("delete subtask -> 204", r.status_code == 204, f"got {r.status_code}")
    r = client.patch(
        f"/api/tasks/{subtask_host['id']}/subtasks/{subtask['id']}",
        json={"title": "Nope"},
    )
    check("deleted subtask patch -> 404", r.status_code == 404, f"got {r.status_code}")
    check(
        "deleted subtask absent from task",
        client.get(f"/api/tasks/{subtask_host['id']}").json().get("subtasks") == [],
    )
    with engine.connect() as conn:
        srow = conn.execute(
            text("SELECT deleted_at, version FROM subtasks WHERE id = :id"),
            {"id": subtask["id"]},
        ).mappings().first()
        check(
            "subtask delete is a tombstone",
            srow is not None and srow["deleted_at"] is not None and srow["version"] == 2,
            str(dict(srow)) if srow else "missing",
        )

    project_task = client.post(
        "/api/tasks",
        json={"title": "Project survivor", "project_id": sync_project["id"]},
    ).json()
    project_task_version = project_task["version"]
    r = client.delete(f"/api/projects/{sync_project['id']}")
    check("delete project -> 204", r.status_code == 204, f"got {r.status_code}")
    check(
        "deleted project -> 404",
        client.get(f"/api/projects/{sync_project['id']}").status_code == 404,
    )
    check(
        "deleted project excluded from list",
        all(p["id"] != sync_project["id"] for p in client.get("/api/projects").json()),
    )
    after_unlink = client.get(f"/api/tasks/{project_task['id']}")
    check(
        "project delete keeps and unlinks task",
        after_unlink.status_code == 200 and after_unlink.json().get("project_id") is None,
        f"status={after_unlink.status_code} body={after_unlink.text[:200]}",
    )
    check(
        "project unlink increments task version",
        after_unlink.json().get("version") == project_task_version + 1,
        f"{project_task_version} -> {after_unlink.json().get('version')}",
    )
    with engine.connect() as conn:
        prow = conn.execute(
            text("SELECT sync_id, deleted_at, version FROM projects WHERE id = :id"),
            {"id": sync_project["id"]},
        ).mappings().first()
        check(
            "project delete is a tombstone",
            prow is not None
            and prow["deleted_at"] is not None
            and prow["sync_id"] == sync_project["sync_id"]
            and prow["version"] == 2,
            str(dict(prow)) if prow else "missing",
        )
    recreated = client.post("/api/projects", json={"name": "Sync Tombstone Project"})
    check("project name can be reused after delete", recreated.status_code == 201, f"got {recreated.status_code}: {recreated.text[:200]}")
    if recreated.status_code == 201:
        check(
            "recreated project gets new sync_id",
            recreated.json()["sync_id"] != sync_project["sync_id"],
        )

    # ------------------------------------------------------------ SQLite FK pragma
    section("SQLite foreign keys")
    with engine.connect() as conn:
        fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar()
    check("SQLite foreign_keys pragma enabled", fk_enabled == 1, f"pragma={fk_enabled}")

    # ------------------------------------------------------------ Daily log
    section("Daily log")
    query_count = {"n": 0}

    def _count_queries(conn, cursor, statement, parameters, context, executemany):
        query_count["n"] += 1

    event.listen(engine, "before_cursor_execute", _count_queries)
    try:
        r = client.get("/api/daily-log")
    finally:
        event.remove(engine, "before_cursor_execute", _count_queries)
    check("daily-log -> 200", r.status_code == 200, f"got {r.status_code}: {r.text[:200]}")
    if r.status_code == 200:
        body = r.json()
        check("daily-log does not block on AI summary", body.get("ai_summary") is None, str(body.get("ai_summary")))
        check("daily-log eager loads relationships", query_count["n"] <= 20, f"queries={query_count['n']}")

    r = client.get(f"/api/ai/daily-summary/{today_npt().isoformat()}")
    check("separate daily summary endpoint -> 200", r.status_code == 200, f"got {r.status_code}: {r.text[:200]}")

    # ------------------------------------------------------------ AI search
    section("AI search")
    r = client.post("/api/ai/execute-search", json={"query": "overdue"})
    check("execute-search with naive heuristic date -> 200", r.status_code == 200, f"got {r.status_code}: {r.text[:200]}")

    # ------------------------------------------------------------ Migration metadata
    section("Migration script metadata")
    script_path = os.path.join(_PROJECT_ROOT, "backend", "scripts", "migrate_sqlite_to_postgres.py")
    spec = importlib.util.spec_from_file_location("migrate_sqlite_to_postgres", script_path)
    migrate_mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(migrate_mod)
    check(
        "migration tables all exist in metadata",
        set(migrate_mod.TABLES) <= set(Base.metadata.tables),
        str(set(migrate_mod.TABLES) - set(Base.metadata.tables)),
    )
    check(
        "migration omits dropped tables",
        not ({"daily_reflections", "ai_suggestions"} & set(migrate_mod.TABLES)),
        str(migrate_mod.TABLES),
    )

    # ------------------------------------------------------------ Quote cache
    section("Quote cache")
    original_fetch = quote_router._fetch_remote

    async def _fake_fetch():
        return quote_router.QuoteResponse(text="fresh quote", author=None, date="")

    quote_router._fetch_remote = _fake_fetch
    quote_router._cache.clear()
    quote_router._cache["1999-01-01"] = quote_router.QuoteResponse(
        text="stale quote", author=None, date="1999-01-01"
    )
    try:
        result = asyncio.run(quote_router.get_quote())
        check("quote returns current day", result.text == "fresh quote", result.text)
        check(
            "quote cache only keeps current day",
            list(quote_router._cache.keys()) == [today_npt().isoformat()],
            str(list(quote_router._cache.keys())),
        )
    finally:
        quote_router._fetch_remote = original_fetch
        quote_router._cache.clear()

    # ------------------------------------------------------------ Rate limiting (last)
    section("Login rate limiting")
    last_status = None
    for _ in range(5):
        rr = client.post("/api/auth/login", json={"username": "tester", "password": "wrong-password"})
        last_status = rr.status_code
    check("five failed logins return 401", last_status == 401, f"last={last_status}")
    rr = client.post(
        "/api/auth/login",
        json={"username": "tester", "password": "regression-password-123"},
    )
    check("sixth login attempt rate limited -> 429", rr.status_code == 429, f"got {rr.status_code}")
    check("rate limit includes Retry-After", "retry-after" in {k.lower() for k in rr.headers}, str(rr.headers))


# ---------------------------------------------------------------- Alembic sync migration
section("Alembic sync migration")
migration_db = "/tmp/nexus_migration_regression.db"
if os.path.exists(migration_db):
    os.remove(migration_db)
mig_env = os.environ.copy()
mig_env["DATABASE_URL"] = f"sqlite:///{migration_db}"


def run_alembic(*args):
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_PROJECT_ROOT,
        env=mig_env,
        capture_output=True,
        text=True,
    )


try:
    r = run_alembic("upgrade", "a2b3c4d5e6f7")
    check("alembic upgrade to previous head", r.returncode == 0, r.stderr[-500:])
    if r.returncode == 0:
        con = sqlite3.connect(migration_db)
        con.executescript(
            """
            INSERT INTO projects (id, name, category) VALUES (1, 'Migrated Project', 'Work');
            INSERT INTO tags (id, name) VALUES (1, 'MigratedTag');
            INSERT INTO tasks (id, title, project_id) VALUES (1, 'Migrated Task', 1);
            INSERT INTO tasks (id, title) VALUES (2, 'Blocking Task');
            INSERT INTO subtasks (id, task_id, title) VALUES (1, 1, 'Migrated Subtask');
            INSERT INTO task_dependencies (id, task_id, depends_on_id) VALUES (1, 1, 2);
            INSERT INTO focus_sessions (id, task_id, planned_minutes, status)
                VALUES (1, 1, 25, 'completed');
            INSERT INTO user_settings (id, user_key, timezone)
                VALUES (1, 'default', 'Asia/Kathmandu');
            """
        )
        con.commit()
        con.close()

        r = run_alembic("upgrade", "head")
        check("alembic upgrade head", r.returncode == 0, r.stderr[-500:])
        if r.returncode == 0:
            con = sqlite3.connect(migration_db)
            for table, expected in [
                ("projects", 1),
                ("tags", 1),
                ("tasks", 2),
                ("subtasks", 1),
                ("task_dependencies", 1),
                ("focus_sessions", 1),
                ("user_settings", 1),
            ]:
                rows = con.execute(
                    f"SELECT sync_id, version, deleted_at FROM {table}"
                ).fetchall()
                check(
                    f"{table}: rows preserved and backfilled",
                    len(rows) == expected
                    and all(s and len(s) == 36 for s, v, d in rows)
                    and len({s for s, v, d in rows}) == len(rows)
                    and all(v == 1 and d is None for s, v, d in rows),
                    str(rows),
                )

            sync_ops = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_operations'"
            ).fetchone()
            check("sync_operations table exists after upgrade", bool(sync_ops), "")
            op_indexes = con.execute("PRAGMA index_list('sync_operations')").fetchall()
            check(
                "sync_operations.op_id has a unique index",
                any(row[1] == "ix_sync_operations_op_id" and row[2] == 1 for row in op_indexes),
                str(op_indexes),
            )
            con.close()

            r = run_alembic("downgrade", "a2b3c4d5e6f7")
            check("alembic downgrade to previous head", r.returncode == 0, r.stderr[-500:])
            if r.returncode == 0:
                con = sqlite3.connect(migration_db)
                dropped = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_operations'"
                ).fetchone()
                con.close()
                check("sync_operations table dropped by downgrade", not dropped, str(dropped))
            r = run_alembic("upgrade", "head")
            check("alembic re-upgrade head", r.returncode == 0, r.stderr[-500:])

            if r.returncode == 0:
                con = sqlite3.connect(migration_db)
                con.execute("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = 1")
                con.execute(
                    "INSERT INTO projects (id, name, sync_id, deleted_at) "
                    "VALUES (2, 'Migrated Project', ?, CURRENT_TIMESTAMP)",
                    (str(uuid.uuid4()),),
                )
                con.execute(
                    "INSERT INTO projects (id, name, sync_id) VALUES (3, 'Migrated Project', ?)",
                    (str(uuid.uuid4()),),
                )
                con.commit()
                try:
                    con.execute(
                        "INSERT INTO projects (id, name, sync_id) "
                        "VALUES (4, 'Migrated Project', ?)",
                        (str(uuid.uuid4()),),
                    )
                    duplicate_rejected = False
                except sqlite3.IntegrityError:
                    duplicate_rejected = True
                con.rollback()
                check(
                    "partial unique rejects active duplicate, allows tombstones",
                    duplicate_rejected,
                )
                con.close()
finally:
    if os.path.exists(migration_db):
        os.remove(migration_db)


print(f"\n{passes} passed, {len(failures)} failed")
if failures:
    for name, detail in failures:
        print(f"  FAILED: {name} -- {detail}")
    raise SystemExit(1)
