#!/usr/bin/env python3
"""Offline-sync API tests (O2).

Covers snapshot shape, sync-id CRUD round trips, idempotent replay,
optimistic concurrency conflicts, tombstones and relation cleanup,
invalid-payload rollback, focus-session single-active/minutes invariants,
and user settings sync. Runs against isolated SQLite via TestClient.

Run: backend/.venv/bin/python backend/tests/sync_test.py
"""
import os
import sys
import uuid
from datetime import datetime, timezone

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

_TMP_DB = "/tmp/nexus_sync_test.db"
if os.path.exists(_TMP_DB):
    os.remove(_TMP_DB)

os.environ["DATABASE_URL"] = f"sqlite:///{_TMP_DB}"
os.environ["AUTH_USERNAME"] = "tester"
os.environ["AUTH_PASSWORD"] = "regression-password-123"
os.environ["JWT_SECRET"] = "regression-jwt-secret-that-is-longer-than-32-chars"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from backend.app.main import app  # noqa: E402

passes = 0
failures = []
op_counter = 0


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


def new_uuid() -> str:
    return str(uuid.uuid4())


def make_op(entity: str, action: str, sync_id: str, base_version: int = 0, data=None):
    global op_counter
    op_counter += 1
    return {
        "op_id": f"sync-test-{op_counter}-{uuid.uuid4()}",
        "entity": entity,
        "action": action,
        "sync_id": sync_id,
        "base_version": base_version,
        "data": {} if data is None else data,
    }


def find_row(snapshot: dict, collection: str, sync_id: str):
    for row in snapshot.get(collection, []):
        if row.get("sync_id") == sync_id:
            return row
    return None


with TestClient(app) as client:
    anon = TestClient(app)

    section("Auth required")
    r = anon.get("/api/sync/snapshot")
    check("snapshot without token -> 401", r.status_code == 401, f"got {r.status_code}")
    r = anon.post("/api/sync/push", json={"operations": []})
    check("push without token -> 401", r.status_code == 401, f"got {r.status_code}")

    r = client.post(
        "/api/auth/login",
        json={"username": "tester", "password": "regression-password-123"},
    )
    check("login works", r.status_code == 200, r.text[:200])
    token = r.json().get("access_token", "") if r.status_code == 200 else ""
    client.headers.update({"Authorization": f"Bearer {token}"})

    def snapshot():
        resp = client.get("/api/sync/snapshot")
        check("snapshot -> 200", resp.status_code == 200, f"got {resp.status_code}: {resp.text[:200]}")
        return resp.json() if resp.status_code == 200 else {}

    def push(operations, device_id="sync-test-device"):
        resp = client.post(
            "/api/sync/push",
            json={"device_id": device_id, "operations": operations},
        )
        check("push -> 200", resp.status_code == 200, f"got {resp.status_code}: {resp.text[:300]}")
        return resp.json() if resp.status_code == 200 else {}

    # ------------------------------------------------------------ Snapshot shape
    section("Snapshot shape and existing API data")
    r = client.post("/api/projects", json={"name": "API Project", "category": "Work"})
    api_project = r.json()
    api_tag = client.post("/api/tags", json={"name": "APITag"}).json()
    api_task = client.post(
        "/api/tasks",
        json={
            "title": "API Task",
            "project_id": api_project["id"],
            "tag_ids": [api_tag["id"]],
            "priority": "urgent",
        },
    ).json()

    snap = snapshot()
    for key in (
        "server_time", "schema_version", "projects", "tags", "tasks",
        "subtasks", "task_dependencies", "focus_sessions", "user_settings",
    ):
        check(f"snapshot has {key}", key in snap, str(snap.keys()))
    check("snapshot schema_version is 1", snap.get("schema_version") == 1, str(snap.get("schema_version")))
    check("snapshot lists are lists", all(isinstance(snap[k], list) for k in (
        "projects", "tags", "tasks", "subtasks",
        "task_dependencies", "focus_sessions", "user_settings",
    )), "non-list collection")
    check("snapshot created default settings", len(snap["user_settings"]) >= 1, str(snap["user_settings"]))
    api_proj_row = find_row(snap, "projects", api_project["sync_id"])
    check(
        "API project appears with sync metadata",
        bool(api_proj_row) and api_proj_row["version"] == 1 and api_proj_row["deleted_at"] is None,
        str(api_proj_row),
    )
    api_task_row = find_row(snap, "tasks", api_task["sync_id"])
    check(
        "snapshot task resolves project and tags by sync_id",
        bool(api_task_row)
        and api_task_row["project_sync_id"] == api_project["sync_id"]
        and api_task_row["tag_sync_ids"] == [api_tag["sync_id"]]
        and api_task_row["version"] == 1,
        str(api_task_row),
    )

    # ------------------------------------------------------------ CRUD round trip
    section("Push CRUD and relation resolution")
    p1, t1, t2, task1, sub1 = [new_uuid() for _ in range(5)]
    create_ops = [
        make_op("project", "upsert", p1, 0, {
            "name": "Sync Project", "description": "from device",
            "color": "#123456", "category": "Work",
        }),
        make_op("tag", "upsert", t1, 0, {"name": "SyncTagOne", "color": "#111111"}),
        make_op("tag", "upsert", t2, 0, {"name": "SyncTagTwo", "color": "#222222"}),
        make_op("task", "upsert", task1, 0, {
            "title": "Sync Task",
            "description": "round trip",
            "status": "planned",
            "priority": "high",
            "due_date": "2026-12-26T04:15:00+00:00",
            "estimated_minutes": 45,
            "spent_minutes": 5,
            "category": "Work",
            "project_sync_id": p1,
            "tag_sync_ids": [t1, t2],
            "ai_metadata": {"source": "sync-test"},
        }),
        make_op("subtask", "upsert", sub1, 0, {
            "task_sync_id": task1, "title": "Subtask One", "order": 1,
        }),
    ]
    res = push(create_ops)
    results = res.get("results", [])
    check("create batch returns one result per op", len(results) == 5, str(len(results)))
    check("all create ops applied at version 1", all(
        x["status"] == "applied" and x["version"] == 1 and not x["replayed"]
        for x in results
    ), str(results))
    check("subtask relation resolved by sync_id",
          results[-1].get("server", {}).get("task_sync_id") == task1,
          str(results[-1]))
    task_res = results[3].get("server", {})
    check("task create resolves project/tags",
          task_res.get("project_sync_id") == p1
          and set(task_res.get("tag_sync_ids", [])) == {t1, t2},
          str(task_res))

    snap = snapshot()
    row = find_row(snap, "tasks", task1)
    check(
        "snapshot task preserves fields and relations",
        bool(row)
        and row["title"] == "Sync Task"
        and row["description"] == "round trip"
        and row["status"] == "planned"
        and row["priority"] == "high"
        and row["estimated_minutes"] == 45
        and row["spent_minutes"] == 5
        and row["project_sync_id"] == p1
        and set(row["tag_sync_ids"]) == {t1, t2}
        and row["ai_metadata"] == {"source": "sync-test"},
        str(row),
    )
    check("snapshot subtask points at task sync_id",
          find_row(snap, "subtasks", sub1).get("task_sync_id") == task1,
          str(find_row(snap, "subtasks", sub1)))

    # Update task relations (project move, tag replacement, done state)
    p2, t3 = new_uuid(), new_uuid()
    update_ops = [
        make_op("project", "upsert", p2, 0, {"name": "Second Sync Project"}),
        make_op("tag", "upsert", t3, 0, {"name": "SyncTagThree"}),
        make_op("task", "upsert", task1, 1, {
            "title": "Sync Task Updated",
            "status": "done",
            "description": None,
            "project_sync_id": p2,
            "tag_sync_ids": [t3],
            "estimated_minutes": None,
        }),
        make_op("subtask", "upsert", sub1, 1, {
            "title": "Subtask Updated", "is_completed": True, "order": 3,
        }),
    ]
    res = push(update_ops)
    results = res.get("results", [])
    check("update ops applied and bump version to 2",
          all(x["status"] == "applied" for x in results)
          and results[2]["version"] == 2 and results[3]["version"] == 2,
          str(results))
    updated = results[2].get("server", {})
    check(
        "task relation update reflected in server row",
        updated.get("title") == "Sync Task Updated"
        and updated.get("project_sync_id") == p2
        and updated.get("tag_sync_ids") == [t3]
        and updated.get("status") == "done"
        and updated.get("completed_at") is not None
        and updated.get("estimated_minutes") is None,
        str(updated),
    )
    snap = snapshot()
    check("snapshot task update persisted",
          find_row(snap, "tasks", task1).get("project_sync_id") == p2, "")
    check("snapshot subtask update persisted",
          find_row(snap, "subtasks", sub1).get("title") == "Subtask Updated"
          and find_row(snap, "subtasks", sub1).get("is_completed") is True,
          str(find_row(snap, "subtasks", sub1)))

    # Dependency relation resolution and relation update
    ta, tb, tc, dep1 = [new_uuid() for _ in range(4)]
    res = push([
        make_op("task", "upsert", ta, 0, {"title": "Dep Task A"}),
        make_op("task", "upsert", tb, 0, {"title": "Dep Task B"}),
        make_op("task", "upsert", tc, 0, {"title": "Dep Task C"}),
        make_op("task_dependency", "upsert", dep1, 0, {
            "task_sync_id": ta, "depends_on_sync_id": tb,
        }),
    ])
    results = res.get("results", [])
    check("dependency created by sync_id",
          results[-1]["status"] == "applied"
          and results[-1]["server"]["task_sync_id"] == ta
          and results[-1]["server"]["depends_on_sync_id"] == tb,
          str(results[-1]))
    res = push([make_op("task_dependency", "upsert", dep1, 1, {
        "depends_on_sync_id": tc,
    })])
    result = res["results"][0]
    check("dependency relation update applied",
          result["status"] == "applied" and result["version"] == 2
          and result["server"]["task_sync_id"] == ta
          and result["server"]["depends_on_sync_id"] == tc,
          str(result))
    # Would form cycle ta -> tc and tc -> ta
    bad_dep = new_uuid()
    res = push([make_op("task_dependency", "upsert", bad_dep, 0, {
        "task_sync_id": tc, "depends_on_sync_id": ta,
    })])
    check("circular dependency rejected",
          res["results"][0]["status"] == "rejected"
          and "circular" in (res["results"][0].get("error") or "").lower(),
          str(res["results"][0]))
    res = push([make_op("task_dependency", "upsert", new_uuid(), 0, {
        "task_sync_id": ta, "depends_on_sync_id": tc,
    })])
    check("duplicate dependency rejected",
          res["results"][0]["status"] == "rejected"
          and "already exists" in (res["results"][0].get("error") or ""),
          str(res["results"][0]))

    # ------------------------------------------------------------ Idempotency
    section("Duplicate push idempotency")
    before = snapshot()
    before_task_count = len(before["tasks"])
    res = push(update_ops)
    check("replayed batch returns stored results marked replayed",
          len(res["results"]) == len(update_ops)
          and all(x["replayed"] is True and x["status"] == "applied" for x in res["results"]),
          str(res["results"]))
    check("replayed update returns original version 2",
          res["results"][2]["version"] == 2, str(res["results"][2]))
    after = snapshot()
    check("replay did not add rows", len(after["tasks"]) == before_task_count,
          f"{len(after['tasks'])} vs {before_task_count}")
    check("replay did not bump version",
          find_row(after, "tasks", task1)["version"] == 2
          and find_row(after, "tasks", task1)["title"] == "Sync Task Updated",
          str(find_row(after, "tasks", task1)))
    # Duplicate create op does not duplicate project
    create_one = make_op("project", "upsert", new_uuid(), 0, {"name": "Replay Project"})
    first = push([create_one])["results"][0]
    count_before = len(snapshot()["projects"])
    replay = push([create_one])["results"][0]
    count_after = len(snapshot()["projects"])
    check("create replay is applied + marked replayed",
          first["status"] == "applied" and replay["status"] == "applied" and replay["replayed"] is True,
          f"{first} / {replay}")
    check("create replay does not duplicate project", count_before == count_after,
          f"{count_before} vs {count_after}")

    # ------------------------------------------------------------ Conflicts
    section("Stale version conflicts")
    stale_op = make_op("task", "upsert", task1, 1, {
        "title": "Should Not Apply", "status": "inbox",
    })
    res = push([stale_op])
    result = res["results"][0]
    check("stale update -> conflict", result["status"] == "conflict", str(result))
    check("conflict returns current server row, not overwrite",
          result.get("server", {}).get("version") == 2
          and result.get("server", {}).get("title") == "Sync Task Updated"
          and result.get("version") == 2,
          str(result))
    snap = snapshot()
    check("conflict left row untouched",
          find_row(snap, "tasks", task1)["title"] == "Sync Task Updated"
          and find_row(snap, "tasks", task1)["version"] == 2,
          str(find_row(snap, "tasks", task1)))
    res = push([make_op("task", "upsert", new_uuid(), 3, {"title": "Ghost"})])
    result = res["results"][0]
    check("update non-existent row -> conflict not_found",
          result["status"] == "conflict" and result["server"] is None
          and "not found" in (result.get("error") or "").lower(),
          str(result))
    res = push([make_op("task", "upsert", new_uuid(), 0, {"status": "doing"})])
    check("create missing required field -> rejected",
          res["results"][0]["status"] == "rejected"
          and "title" in (res["results"][0].get("error") or "").lower(),
          str(res["results"][0]))

    # ------------------------------------------------------------ Invalid payloads
    section("Invalid payload rollback and per-op results")
    rb_id = new_uuid()
    res = push([make_op("task", "upsert", rb_id, 0, {"title": "Rollback Target"})])
    check("rollback target created", res["results"][0]["status"] == "applied", str(res["results"]))

    bad_rel = make_op("task", "upsert", rb_id, 1, {
        "title": "Should Roll Back", "project_sync_id": str(uuid.uuid4()),
    })
    res = push([bad_rel])
    result = res["results"][0]
    check("update with missing project relation rejected",
          result["status"] == "rejected" and "project not found" in (result.get("error") or "").lower(),
          str(result))
    snap = snapshot()
    row = find_row(snap, "tasks", rb_id)
    check("rejected relation update rolled back",
          row["title"] == "Rollback Target" and row["version"] == 1,
          str(row))
    replay_bad = push([bad_rel])["results"][0]
    check("rejected op replay returns same rejected result",
          replay_bad["status"] == "rejected" and replay_bad["replayed"] is True,
          str(replay_bad))

    for label, data in [
        ("invalid status enum", {"status": "bogus"}),
        ("unknown extra field", {"title": "Nope", "extra_field": 1}),
        ("null required title", {"title": None}),
        ("invalid sync_id relation", {"project_sync_id": "not-a-uuid"}),
    ]:
        res = push([make_op("task", "upsert", rb_id, 1, data)])
        check(f"{label} -> rejected", res["results"][0]["status"] == "rejected",
              str(res["results"][0]))
    snap = snapshot()
    row = find_row(snap, "tasks", rb_id)
    check("failed validation ops did not change row version/title",
          row["title"] == "Rollback Target" and row["version"] == 1, str(row))

    res = push([make_op("project", "delete", p2, 1, {"name": "bad delete data"})])
    check("delete op with data rejected",
          res["results"][0]["status"] == "rejected", str(res["results"][0]))
    check("rejected delete left project active",
          find_row(snapshot(), "projects", p2)["deleted_at"] is None, "")

    res = push([
        make_op("task", "upsert", new_uuid(), 0, {"priority": "urgent"}),
        make_op("tag", "upsert", new_uuid(), 0, {"name": "After Reject Tag"}),
    ])
    check("per-op results: rejected op does not block following valid op",
          res["results"][0]["status"] == "rejected"
          and res["results"][1]["status"] == "applied",
          str(res["results"]))

    r = client.post("/api/sync/push", json={"operations": [{
        "op_id": "bad-envelope", "entity": "task", "action": "upsert",
        "sync_id": "not-a-uuid", "base_version": 0, "data": {"title": "x"},
    }]})
    check("malformed envelope -> 422", r.status_code == 422, f"got {r.status_code}: {r.text[:200]}")
    r = client.post("/api/sync/push", json={"operations": [{
        "op_id": "bad-entity", "entity": "activity_log", "action": "upsert",
        "sync_id": new_uuid(), "base_version": 0, "data": {},
    }]})
    check("unknown entity -> 422", r.status_code == 422, f"got {r.status_code}")

    # ------------------------------------------------------------ Tombstones
    section("Tombstones and relation cleanup")
    p_tomb, parent_id, child_id, blocking_id = [new_uuid() for _ in range(4)]
    sub_tomb, dep_tomb, fs_tomb, tag_tomb = [new_uuid() for _ in range(4)]
    res = push([
        make_op("project", "upsert", p_tomb, 0, {"name": "Delete Me Project"}),
        make_op("tag", "upsert", tag_tomb, 0, {"name": "Delete Me Tag"}),
        make_op("task", "upsert", parent_id, 0, {
            "title": "Parent To Delete", "project_sync_id": p_tomb,
            "tag_sync_ids": [tag_tomb],
        }),
        make_op("task", "upsert", blocking_id, 0, {"title": "Blocking Task"}),
        make_op("task", "upsert", child_id, 0, {
            "title": "Child Task", "parent_task_sync_id": parent_id,
        }),
        make_op("subtask", "upsert", sub_tomb, 0, {
            "task_sync_id": parent_id, "title": "Child Subtask",
        }),
        make_op("task_dependency", "upsert", dep_tomb, 0, {
            "task_sync_id": parent_id, "depends_on_sync_id": blocking_id,
        }),
        make_op("focus_session", "upsert", fs_tomb, 0, {
            "task_sync_id": parent_id, "planned_minutes": 25,
            "started_at": "2026-12-25T10:00:00+00:00",
        }),
    ])
    check("cleanup fixture applied",
          all(x["status"] == "applied" for x in res.get("results", [])),
          str(res))

    res = push([make_op("task", "delete", parent_id, 1)])
    delete_result = res["results"][0]
    check("task delete -> applied tombstone version 2",
          delete_result["status"] == "applied"
          and delete_result["version"] == 2
          and delete_result["server"]["deleted_at"] is not None
          and delete_result["server"]["tag_sync_ids"] == [],
          str(delete_result))
    snap = snapshot()
    check("deleted task remains in snapshot as tombstone",
          find_row(snap, "tasks", parent_id)["deleted_at"] is not None, "")
    check("subtasks tombstoned with task delete",
          find_row(snap, "subtasks", sub_tomb)["deleted_at"] is not None
          and find_row(snap, "subtasks", sub_tomb)["version"] == 2,
          str(find_row(snap, "subtasks", sub_tomb)))
    check("dependencies tombstoned with task delete",
          find_row(snap, "task_dependencies", dep_tomb)["deleted_at"] is not None
          and find_row(snap, "task_dependencies", dep_tomb)["version"] == 2,
          str(find_row(snap, "task_dependencies", dep_tomb)))
    child_row = find_row(snap, "tasks", child_id)
    check("child task unlinked and version bumped",
          child_row["parent_task_sync_id"] is None and child_row["version"] == 2,
          str(child_row))
    fs_row = find_row(snap, "focus_sessions", fs_tomb)
    check("focus session unlinked from deleted task",
          fs_row["task_sync_id"] is None and fs_row["version"] == 2,
          str(fs_row))
    res = push([make_op("focus_session", "delete", fs_tomb, 2)])
    check("cleanup fixture's unlinked active focus session can be tombstoned",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["server"]["deleted_at"] is not None,
          str(res["results"][0]))
    check("dead task excluded from normal tasks API",
          all(t["sync_id"] != parent_id for t in client.get("/api/tasks?limit=5000").json()),
          "")

    res = push([make_op("task", "delete", parent_id, 2)])
    check("repeat delete with new op_id is applied no-op",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["version"] == 2,
          str(res["results"][0]))
    res = push([make_op("task", "delete", parent_id, 1)])
    check("stale delete conflicts and returns tombstone",
          res["results"][0]["status"] == "conflict"
          and res["results"][0]["server"]["deleted_at"] is not None,
          str(res["results"][0]))
    res = push([make_op("task", "upsert", parent_id, 2, {"title": "Resurrect"})])
    check("upsert on tombstoned row conflicts without resurrecting",
          res["results"][0]["status"] == "conflict"
          and find_row(snapshot(), "tasks", parent_id)["deleted_at"] is not None,
          str(res["results"][0]))

    # Project delete unlinks tasks
    p_del, p_task = new_uuid(), new_uuid()
    push([
        make_op("project", "upsert", p_del, 0, {"name": "Project To Delete"}),
        make_op("task", "upsert", p_task, 0, {
            "title": "Project Task", "project_sync_id": p_del,
        }),
    ])
    res = push([make_op("project", "delete", p_del, 1)])
    check("project delete applied tombstone",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["server"]["deleted_at"] is not None,
          str(res["results"][0]))
    snap = snapshot()
    check("project delete unlinks task and bumps version",
          find_row(snap, "tasks", p_task)["project_sync_id"] is None
          and find_row(snap, "tasks", p_task)["version"] == 2,
          str(find_row(snap, "tasks", p_task)))
    res = push([make_op("project", "upsert", new_uuid(), 0, {"name": "Project To Delete"})])
    check("deleted project name can be reused",
          res["results"][0]["status"] == "applied", str(res["results"][0]))

    # Tag delete unlinks joins
    t_del, t_task = new_uuid(), new_uuid()
    push([
        make_op("tag", "upsert", t_del, 0, {"name": "Tag To Delete"}),
        make_op("task", "upsert", t_task, 0, {
            "title": "Tagged Task", "tag_sync_ids": [t_del],
        }),
    ])
    res = push([make_op("tag", "delete", t_del, 1)])
    check("tag delete applied tombstone",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["server"]["deleted_at"] is not None,
          str(res["results"][0]))
    snap = snapshot()
    tag_task_row = find_row(snap, "tasks", t_task)
    check("tag delete clears join and bumps task version",
          tag_task_row["tag_sync_ids"] == [] and tag_task_row["version"] == 2,
          str(tag_task_row))
    res = push([make_op("tag", "upsert", new_uuid(), 0, {"name": "Tag To Delete"})])
    check("deleted tag name can be reused",
          res["results"][0]["status"] == "applied", str(res["results"][0]))

    res = push([make_op("project", "upsert", new_uuid(), 0, {"name": "Second Sync Project"})])
    check("duplicate active project name rejected",
          res["results"][0]["status"] == "rejected", str(res["results"][0]))
    res = push([make_op("tag", "upsert", new_uuid(), 0, {"name": "SyncTagThree"})])
    check("duplicate active tag name rejected",
          res["results"][0]["status"] == "rejected", str(res["results"][0]))

    # ------------------------------------------------------------ Focus invariants
    section("Focus single-active invariant and minute idempotency")
    focus_task = new_uuid()
    push([make_op("task", "upsert", focus_task, 0, {"title": "Focus Target"})])
    f1, f2, f3, f4, f5, f6 = [new_uuid() for _ in range(6)]
    res = push([make_op("focus_session", "upsert", f1, 0, {
        "task_sync_id": focus_task, "planned_minutes": 30,
        "started_at": "2026-12-25T10:00:00+00:00",
    })])
    check("start active focus session applied",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["server"]["status"] == "active",
          str(res["results"][0]))
    snap = snapshot()
    check("starting focus does not add minutes or bump task yet",
          find_row(snap, "tasks", focus_task)["spent_minutes"] == 0
          and find_row(snap, "tasks", focus_task)["version"] == 1,
          str(find_row(snap, "tasks", focus_task)))
    focus_count = len(snap["focus_sessions"])

    res = push([make_op("focus_session", "upsert", f2, 0, {
        "task_sync_id": focus_task, "planned_minutes": 10,
    })])
    result = res["results"][0]
    check("second active focus conflicts with active server row",
          result["status"] == "conflict"
          and result["server"]["sync_id"] == f1
          and result["server"]["status"] == "active",
          str(result))
    snap = snapshot()
    check("conflicting session was not created",
          len(snap["focus_sessions"]) == focus_count
          and find_row(snap, "focus_sessions", f2) is None,
          f"count={len(snap['focus_sessions'])} expected={focus_count}")

    end_f1 = make_op("focus_session", "upsert", f1, 1, {
        "status": "completed", "actual_minutes": 25,
    })
    res = push([end_f1])
    result = res["results"][0]
    check("ending active session applied and logs minutes",
          result["status"] == "applied" and result["version"] == 2
          and result["server"]["actual_minutes"] == 25
          and result["server"]["ended_at"] is not None,
          str(result))
    snap = snapshot()
    task_row = find_row(snap, "tasks", focus_task)
    check("task spent_minutes increased by 25 once",
          task_row["spent_minutes"] == 25 and task_row["version"] == 2,
          str(task_row))

    res = push([end_f1])
    check("focus end replay marked replayed, same version",
          res["results"][0]["replayed"] is True
          and res["results"][0]["version"] == 2,
          str(res["results"][0]))
    snap = snapshot()
    task_row = find_row(snap, "tasks", focus_task)
    check("focus end replay did not duplicate minutes",
          task_row["spent_minutes"] == 25 and task_row["version"] == 2,
          str(task_row))

    res = push([make_op("focus_session", "upsert", f1, 1, {
        "status": "completed", "actual_minutes": 25,
    })])
    check("new stale end op conflicts",
          res["results"][0]["status"] == "conflict"
          and res["results"][0]["server"]["version"] == 2,
          str(res["results"][0]))
    snap = snapshot()
    task_row = find_row(snap, "tasks", focus_task)
    check("stale end op did not duplicate minutes",
          task_row["spent_minutes"] == 25 and task_row["version"] == 2,
          str(task_row))

    res = push([make_op("focus_session", "upsert", f1, 2, {"actual_minutes": 20})])
    check("editing ended session minutes applies delta",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["version"] == 3
          and res["results"][0]["server"]["actual_minutes"] == 20
          and res["results"][0]["server"]["status"] == "completed",
          str(res["results"][0]))
    snap = snapshot()
    task_row = find_row(snap, "tasks", focus_task)
    check("task minutes corrected down by delta 5",
          task_row["spent_minutes"] == 20 and task_row["version"] == 3,
          str(task_row))

    res = push([make_op("focus_session", "upsert", f3, 0, {
        "task_sync_id": focus_task, "planned_minutes": 15,
    })])
    check("new active session allowed after previous ended",
          res["results"][0]["status"] == "applied", str(res["results"][0]))
    res = push([make_op("focus_session", "upsert", f4, 0, {
        "task_sync_id": focus_task, "planned_minutes": 10,
    })])
    check("active invariant still blocks another active",
          res["results"][0]["status"] == "conflict", str(res["results"][0]))
    res = push([make_op("focus_session", "upsert", f3, 1, {
        "status": "completed", "actual_minutes": 10,
    })])
    check("second ended session applied",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["version"] == 2,
          str(res["results"][0]))
    snap = snapshot()
    task_row = find_row(snap, "tasks", focus_task)
    check("task minutes accumulate to 30",
          task_row["spent_minutes"] == 30 and task_row["version"] == 4,
          str(task_row))

    # Tombstoning active session frees partial unique index
    push([make_op("focus_session", "upsert", f4, 0, {
        "task_sync_id": focus_task, "planned_minutes": 10,
    })])
    res = push([make_op("focus_session", "delete", f4, 1)])
    check("delete active focus session tombstones it",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["server"]["deleted_at"] is not None,
          str(res["results"][0]))
    res = push([make_op("focus_session", "upsert", f5, 0, {
        "task_sync_id": focus_task, "planned_minutes": 10,
    })])
    check("tombstoned active session no longer blocks new active",
          res["results"][0]["status"] == "applied", str(res["results"][0]))
    res = push([make_op("focus_session", "upsert", f5, 1, {
        "status": "completed", "actual_minutes": 5,
    })])
    check("session after tombstoned active ends cleanly",
          res["results"][0]["status"] == "applied", str(res["results"][0]))

    create_f6 = make_op("focus_session", "upsert", f6, 0, {
        "task_sync_id": focus_task, "planned_minutes": 5,
        "status": "completed", "actual_minutes": 7,
        "started_at": "2026-12-25T11:00:00+00:00",
        "ended_at": "2026-12-25T11:07:00+00:00",
    })
    res = push([create_f6])
    check("creating already-completed session applied",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["server"]["actual_minutes"] == 7,
          str(res["results"][0]))
    snap = snapshot()
    task_row = find_row(snap, "tasks", focus_task)
    check("completed session creation adds minutes once",
          task_row["spent_minutes"] == 42 and task_row["version"] == 6,
          str(task_row))
    push([create_f6])
    task_row = find_row(snapshot(), "tasks", focus_task)
    check("completed session create replay does not add minutes again",
          task_row["spent_minutes"] == 42 and task_row["version"] == 6,
          str(task_row))

    # ------------------------------------------------------------ User settings
    section("User settings sync")
    snap = snapshot()
    active_settings = [s for s in snap["user_settings"] if s["deleted_at"] is None][0]
    s_sync = active_settings["sync_id"]
    s_base = active_settings["version"]
    settings_op = make_op("user_settings", "upsert", s_sync, s_base, {
        "available_start_hour": 9,
        "available_end_hour": 17,
        "timezone": "Asia/Kathmandu",
        "daily_chunks": [{"start": "09:00", "end": "12:00"}],
    })
    res = push([settings_op])
    check("settings update applied and bumps version",
          res["results"][0]["status"] == "applied"
          and res["results"][0]["version"] == s_base + 1
          and res["results"][0]["server"]["available_start_hour"] == 9,
          str(res["results"][0]))
    settings_api = client.get("/api/settings").json()
    check("settings API reflects sync update",
          settings_api["available_start_hour"] == 9
          and settings_api["available_end_hour"] == 17
          and settings_api["daily_chunks"] == [{"start": "09:00", "end": "12:00"}],
          str(settings_api))
    res = push([settings_op])
    check("settings replay returns stored result",
          res["results"][0]["replayed"] is True
          and res["results"][0]["version"] == s_base + 1,
          str(res["results"][0]))
    active_settings = [s for s in snapshot()["user_settings"] if s["deleted_at"] is None][0]
    check("settings replay did not bump version",
          active_settings["version"] == s_base + 1, str(active_settings))
    res = push([make_op("user_settings", "upsert", new_uuid(), 0, {
        "available_start_hour": 8,
    })])
    check("second settings identity conflicts with singleton row",
          res["results"][0]["status"] == "conflict"
          and res["results"][0]["server"]["sync_id"] == s_sync,
          str(res["results"][0]))
    res = push([make_op("user_settings", "upsert", s_sync, s_base, {
        "available_start_hour": 6,
    })])
    check("stale settings update conflicts",
          res["results"][0]["status"] == "conflict"
          and res["results"][0]["server"]["available_start_hour"] == 9,
          str(res["results"][0]))
    res = push([make_op("user_settings", "upsert", s_sync, s_base + 1, {
        "timezone": None,
    })])
    check("null timezone rejected",
          res["results"][0]["status"] == "rejected", str(res["results"][0]))

    # ------------------------------------------------------------ Full snapshot
    section("Final snapshot reconstruction")
    final = snapshot()
    check("final snapshot has all relation maps resolvable", all(
        t["project_sync_id"] is None or find_row(final, "projects", t["project_sync_id"]) is not None
        for t in final["tasks"]
    ) and all(
        t["parent_task_sync_id"] is None or find_row(final, "tasks", t["parent_task_sync_id"]) is not None
        for t in final["tasks"]
    ) and all(
        tag_id in {g["sync_id"] for g in final["tags"]}
        for t in final["tasks"] for tag_id in t["tag_sync_ids"]
    ), "unresolved relation")
    check("final snapshot includes tombstones for content records",
          any(t["deleted_at"] is not None for t in final["tasks"])
          and any(p["deleted_at"] is not None for p in final["projects"])
          and any(t["deleted_at"] is not None for t in final["tags"])
          and any(s["deleted_at"] is not None for s in final["focus_sessions"]),
          "missing tombstone")


print(f"\n{passes} passed, {len(failures)} failed")
if failures:
    for name, detail in failures:
        print(f"  FAILED: {name} -- {detail}")
    raise SystemExit(1)
