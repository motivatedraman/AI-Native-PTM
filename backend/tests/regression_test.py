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
import sys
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


print(f"\n{passes} passed, {len(failures)} failed")
if failures:
    for name, detail in failures:
        print(f"  FAILED: {name} -- {detail}")
    raise SystemExit(1)
