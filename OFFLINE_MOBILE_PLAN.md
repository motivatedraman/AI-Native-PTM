# Nexus OS — Offline Android & Sync Plan

**Status:** proposed  
**Baseline:** `main` at `97c8441` (`feat(ui): rebuild app shell with SP-style sidebar and top bar`)  
**Scope:** Android phone offline use first; web remains online-only for now.

## 1. Confirmed decisions

- **Android first.** No iOS work in this track.
- **Offline phone only initially.** The web app can stay online-only until the mobile sync path is proven.
- **Backend is not deployed yet.** Public deployment with persistent Postgres is a prerequisite, not an afterthought.
- **Single-user app.** No sharing, teams, permissions, real-time collaboration, or CRDT requirement.
- **SQLite on the Android device**, synced with the existing FastAPI server when internet is available.
- **AI stays online-only.** Offline capture and editing use deterministic/local heuristics; AI requests are never queued as hidden background work.
- **Existing product roadmap pauses.** The remaining general UI/product phases in `plan.md` wait until the offline/sync foundation is usable, then resume local-first.

## 2. Goal and success criteria

After one online sign-in and initial sync, the Android app must work through a full day in airplane mode:

- Open without network and show cached Today, Inbox, Projects, Calendar, Kanban, Daily Log, and settings.
- Create, edit, complete, reopen, and delete tasks.
- Manage subtasks, projects, tags, due dates, priority, estimates, notes, dependencies, and recurrence fields that exist at the time of implementation.
- Run the focus timer and log time locally; time survives app kill/restart and syncs later.
- Persist all writes across app restarts and phone reboot.
- On reconnect, push local changes and pull server changes automatically; no duplicate tasks, no double-logged time, no silent loss.
- Surface sync state clearly: offline, pending changes, syncing, synced, last sync time, and conflicts.
- Keep the existing web app and API workflows working.

## 3. Explicit non-goals for this track

Do not build yet:

- iOS app / TestFlight / App Store.
- Offline web/PWA or laptop offline mode.
- Offline AI / local LLM.
- Background sync while the Android app is fully killed; sync runs on app start/resume, network reconnect, manual sync, and after local changes.
- Multi-user sharing, teams, attachments, or collaboration.
- CRDT/event-sourcing sync framework.
- Syncing the SQLite database file through Dropbox/Syncthing/WebDAV. Sync records through the API.
- Full local SQLCipher encryption by default (see open questions).

## 4. Architecture

### 4.1 Hosting

- Deploy the existing FastAPI backend at a public HTTPS URL.
- Use persistent managed Postgres (recommended: Neon free tier, matching `render.yaml` notes) behind Render or a similar Python host.
- Never use ephemeral SQLite on Render for the mobile backend; redeploys would wipe data.
- Configure `DATABASE_URL`, `AUTH_USERNAME`, `AUTH_PASSWORD`, `JWT_SECRET`, and optional AI keys via host secrets.
- Run Alembic migrations for each deploy. Confirm health, login, and data persistence after a restart/redeploy.
- Decide whether existing local `data/app.db` data is migrated to Postgres with the existing `backend/scripts/migrate_sqlite_to_postgres.py` script or whether production starts fresh.

### 4.2 Android app

- Wrap the existing React/Vite build in **Capacitor**; no native rewrite.
- Use a native SQLite plugin (for example `@capacitor-community/sqlite`) for on-device storage.
- Use Capacitor Network/App lifecycle events for reconnect and resume sync triggers.
- Store the API base URL in build/runtime config; never commit secrets.
- Configure CORS on the server for the Capacitor app origin as well as the web origin.
- Store the auth token in Android secure storage (Keystore-backed plugin), not plain `localStorage`.

### 4.3 Client data layer

Keep React components mostly unchanged by putting a platform data facade behind the existing frontend service boundary.

```text
React views/components
        │
        ▼
Frontend data facade (current `api` methods for core entities)
   ├── Web: existing HTTP implementation
   └── Android: local SQLite repository + sync engine
        │
        ▼
   Outbox / sync engine ──HTTPS──▶ /api/sync/push + /api/sync/snapshot
                                          │
                                          ▼
                                   FastAPI + Postgres
```

- Web behavior stays identical.
- Mobile reads come from SQLite.
- Mobile mutations commit to SQLite and append to an outbox in the **same transaction**.
- AI, CSV export, and other online-only actions stay direct HTTP calls and fail gracefully offline.
- Cached daily quote is stored locally; AI status shows unavailable when offline.

### 4.4 Local SQLite identity and metadata

Use two identifiers so existing React numeric IDs do not need a rewrite:

- `id` — local SQLite integer primary key. Components keep using numeric IDs as they do now.
- `sync_id` — stable UUID shared across devices and with the server.
- `server_id` — nullable server integer ID once known.
- `version` — server row version used for conflict detection.
- `deleted_at` — tombstone timestamp for deleted records.

Relations in outbox payloads use `sync_id`, never local integers. The server keeps its current integer primary keys internally and exposes/receives `sync_id` in sync APIs.

Local tables:

```text
projects, tags, tasks, task_tags, subtasks, task_dependencies,
focus_sessions, user_settings, local_meta/quote cache

outbox:
  op_id (UUID), entity, sync_id, base_version, action, payload_json,
  created_at, attempts, last_error, state

conflicts:
  op_id, entity, sync_id, local_payload, server_row, detected_at

sync_state:
  snapshot_version, last_sync_at, device_id, ...
```

### 4.5 Sync protocol

Server endpoints:

- `GET /api/sync/snapshot`
  - Returns all syncable rows for the authenticated single user plus `snapshot_version`.
  - Includes active rows and tombstones (or an explicit deleted-ID list).
  - Excludes heavy server-only audit logs if they are not needed for offline screens.
- `POST /api/sync/push`
  - Accepts a batch of operations: `op_id`, `entity`, `sync_id`, `base_version`, `action` (`upsert`/`delete`), `payload`.
  - Idempotent per `op_id` using a persistent `sync_operations` table, so retried requests never create duplicates or double-log time.
  - Checks `base_version`; on mismatch returns a conflict containing the current server row instead of silently overwriting.
  - Returns per-operation results: accepted with new `version`/`server_id`, conflict, or validation error.
  - Applies relation references by `sync_id` (project, parent task, tags, dependencies).
- V1 pull is full snapshot: personal data volume is small enough. Add a `since` delta cursor only if measured payload size becomes a problem.

Sync cycle:

1. User edits locally → SQLite row update + outbox row in one transaction.
2. When online, push outbox in `created_at` order.
3. Accepted ops update local `version`/`server_id` and leave the outbox; conflicts move to `conflicts`.
4. Pull snapshot and upsert server rows by `sync_id`, never overwriting a row that still has pending local changes.
5. Remove clean local rows absent from snapshot; update `last_sync_at`; refresh UI.
6. Trigger on app start/resume, network reconnect, debounced after changes, and manual “Sync now”.

### 4.6 Deletes and conflicts

- Deletes are soft deletes with `deleted_at` so tombstones propagate across devices.
- Existing API delete endpoints keep returning success/404 semantics while writing tombstones where needed.
- Project deletion still unlinks tasks rather than deleting tasks; tag deletion unlinks task-tag joins.
- No silent overwrite on concurrent edits. For task conflicts, UI should offer:
  - Keep local version (re-push against current server version)
  - Keep server version
  - Keep both (duplicate local as a new task)
- Simpler entities such as settings can use an explicit last-write-wins policy with a visible conflict warning if needed.
- A conflict must never destroy local data before the user chooses or before a safe backup copy exists.

### 4.7 Offline auth

- First sign-in requires network.
- Persist username and token in Android secure storage.
- On cold start offline, allow app to open with cached profile and local data without calling `/api/me`.
- If the token later expires or is rejected, the app remains usable offline and asks for online sign-in only when sync needs it. No unsynced local data is cleared.

### 4.8 Offline AI behavior

- Offline capture: task creation still works with raw title and local heuristic fields.
- Existing client heuristics can fill category/priority/parse fallbacks where available.
- AI parse/enrich/decompose/plan/chat/review controls show `Available when online` and make no network request while offline.
- AI failures never block task CRUD or sync.

## 5. Syncable entity scope (v1)

Include in the first mobile offline release:

- `projects`
- `tags`
- `tasks` including `task_tags`, `project_id`, `parent_task_id`, `ai_metadata`, estimate/spent fields
- `subtasks`
- `task_dependencies`
- `focus_sessions`
- `user_settings`

Server activity logs remain an audit stream. Offline Daily Log is built from local tasks/focus data; online-only AI summary is shown when available. Quote is cached locally per day.

If a feature is added to the server data model later, its phase must add the matching local SQLite migration and sync payload/test in the same change.

## 6. Phase plan (commit-sized)

### O0 — Deploy online backend and persistent database

**Type:** infrastructure/setup; commit only docs/config updates if needed

- Deploy FastAPI publicly over HTTPS (Render or chosen host).
- Provision persistent Postgres (Neon recommended) and set environment secrets.
- Run migrations; verify `/api/health`, login, and persistence across restart.
- Configure backups/restore notes.
- Decide and execute migration of existing local data if desired.
- Verify the API is reachable from phone over cellular data before starting O2.

**Acceptance:** phone browser can log in to the public HTTPS API; redeploy does not lose data.

---

### O1 — Sync-ready schema

**Commit:** `feat(sync): add sync ids, versions, and tombstones`

**Scope**

- Alembic migration adding `sync_id`, `version`, `deleted_at` to syncable entities.
- Backfill `sync_id` UUIDs for existing rows.
- Update models, schemas, and existing delete endpoints for tombstones.
- Ensure queries exclude tombstones while existing API tests keep correct behavior.
- Update task serialization where needed without breaking current frontend.

**Acceptance**

- Existing SQLite database upgrades cleanly with data preserved.
- Every syncable row has a unique `sync_id`.
- Delete semantics remain correct for projects, tags, tasks, subtasks, dependencies, and focus sessions.
- Existing regression/e2e suites pass.

---

### O2 — Sync API

**Commit:** `feat(sync): add idempotent push and snapshot sync endpoints`

**Scope**

- Add `sync_operations` idempotency table and conflict/version handling.
- Add `/api/sync/snapshot` and `/api/sync/push`.
- Resolve relationships by `sync_id`; validate ownership/existence/cycles.
- Add per-operation result handling and transaction safety.
- Tests for:
  - snapshot shape and auth
  - create/update/delete round-trip
  - idempotent duplicate push
  - stale `base_version` conflicts
  - tombstones and relation updates
  - invalid entity/payload rollback behavior
  - focus session single-active invariant still enforced

**Acceptance**

- A curl/API client can snapshot, push a new task, edit it, delete it, and re-snapshot successfully.
- Replaying the same push never duplicates rows or minutes.
- Conflicts return the server row instead of overwriting it.

---

### O3 — Frontend data facade

**Commit:** `refactor(data): route frontend through platform data facade`

**Scope**

- Separate core data methods from online-only methods behind the existing service boundary.
- Keep web implementation behavior identical.
- Prepare an injectable/local adapter interface for Android.
- Define serialization types shared with local SQLite repository.

**Acceptance**

- Web build and current UI behavior unchanged.
- `npm run build` and `npx oxlint src` pass.
- No view-level rewrite required for later mobile adapter.

---

### O4 — Capacitor Android shell and offline session

**Commit:** `feat(mobile): add Capacitor Android shell and secure offline session`

**Scope**

- Add Capacitor Android project/config and build script.
- Add secure token storage and cached profile/session restore.
- Add API base URL config and server CORS support for Capacitor origin.
- Add SQLite dependency and local schema/migration framework (tables may be empty except metadata initially).
- Build installable debug APK.

**Acceptance**

- App launches on Android with online login.
- After first login, app can be reopened in airplane mode without crashing or requiring network.
- Token is stored outside plain localStorage; no secrets committed.
- Debug APK builds reproducibly.

---

### O5 — SQLite mirror and offline reads

**Commit:** `feat(offline): add SQLite local mirror and offline read support`

**Scope**

- Local SQLite schema for v1 syncable entities and metadata.
- Initial snapshot download after login and manual refresh when online.
- Mobile data facade reads tasks/projects/tags/subtasks/focus/settings from SQLite.
- Cache quote/day metadata locally; AI status offline fallback.
- Calendar/holidays/BS date utilities already run locally.
- Daily Log renders from local data; AI summary online-only.

**Acceptance**

- In airplane mode after one sync, Today, Inbox, Projects, Calendar, Kanban, Log, and settings display cached data.
- App kill/relaunch preserves cached data.
- Web app unaffected.

---

### O6 — Offline writes, outbox, and reconnect sync

**Commit:** `feat(sync): add offline outbox and bidirectional reconnect sync`

**Scope**

- Mobile mutations write SQLite + outbox in one transaction:
  - task create/edit/complete/reopen/delete
  - subtask operations
  - project/tag create/update/delete and assignment
  - task dependencies (if in current UI)
  - focus session start/end/time logging
  - settings updates
- Sync engine: push-then-pull snapshot, retry/backoff, network reconnect/app resume/manual sync.
- Local ID handling and sync_id relation resolution.
- Top bar sync indicator: Offline / N pending / Syncing / Synced / Conflict, last sync time, Sync now.
- Handle app kill mid-outbox safely; no duplicate operations.

**Acceptance**

- Airplane-mode create/edit/complete/delete/timer changes survive restart and push once reconnect happens.
- Duplicate sync calls produce no duplicates.
- Server changes pull into phone; unrelated local pending changes are not overwritten.
- Sync failure leaves outbox intact and UI usable.

---

### O7 — Conflict resolution and offline-safe UX

**Commit:** `feat(sync): add conflict resolution and offline-safe UX`

**Scope**

- Conflict list/modal with keep local / keep server / keep both for tasks.
- Safe handling of delete-vs-edit and deleted-parent references.
- Offline banners and disabled/contextual AI actions.
- Handle expired/invalid token without deleting local data.
- Conflict tests covering concurrent edits, deletes, and retries.

**Acceptance**

- Two simulated clients editing the same task produce a visible conflict, never silent loss.
- User can resolve conflicts and sync resumes cleanly.
- Offline AI actions never hang or trigger failed requests repeatedly.

---

### O8 — Android release build, offline verification, and docs

**Commit:** `chore(mobile): add signed Android release build and offline verification`

**Scope**

- Signed release APK build instructions; keystore stored outside repo and backed up by user.
- Offline regression checklist and test coverage for full-day airplane mode.
- Local SQLite migration tests across app versions.
- Update README/KNOWN_ISSUES with build/install/sync/restore instructions.
- Manual device/emulator verification: airplane mode, reboot, reconnect, two-client conflict, server unavailable.

**Acceptance**

- Installable release APK works through the full offline/reconnect checklist.
- All backend/frontend tests and build/lint pass.
- No secrets, keystore, or build artifacts committed.

---

## 7. Fit with the existing product roadmap

- The previous `plan.md` is still a local, untracked working document containing the SP-style product phases.
- Pause schema-changing product phases during O1–O8.
- After O8, resume the remaining product phases in order. Rule for every later phase:
  1. Update backend model + Alembic migration.
  2. Update local SQLite schema/migration.
  3. Update snapshot/push sync payload.
  4. Add offline + sync tests in the same commit/phase.
- Optional pull-forward: deterministic short-syntax capture can move earlier because it improves offline capture, but it must still ship with local schema/sync support.

## 8. Testing and definition of done for every phase

- `backend/tests/regression_test.py` passes.
- `backend/tests/e2e_tests.py` passes against isolated seeded Postgres/SQLite server.
- New sync tests added for non-trivial sync/conflict logic.
- `frontend`: `npm run build` and `npx oxlint src` pass.
- Alembic migration smoke test passes on both SQLite and Postgres.
- Android debug build succeeds.
- No unrelated secrets, env files, APKs, keystores, or generated build output committed.
- Phase committed and pushed to `origin/main`.

## 9. Main risks and mitigations

| Risk | Mitigation |
|---|---|
| Sync bugs lose or duplicate tasks/time | Stable `sync_id`, outbox transaction, idempotent op IDs, conflict tests, push-before-overwrite rule |
| Backend not publicly reachable when internet returns | Complete O0 and test from cellular before mobile sync work |
| Token expires offline | Separate offline access from sync; prompt online only when sync needs auth; never clear local data |
| Android build tooling unavailable on Linux | Confirm Android Studio/JDK or use GitHub Actions APK build |
| Schema changes after sync break local DB | Local migration tests; every future schema phase updates local schema and sync |
| Scope creep back into 13 old phases | Keep O1–O8 focused on offline/sync foundation before resuming product phases |

## 10. Open questions before starting O0

1. **Hosting:** Is Render + Neon the preferred deployment, and do you already have/plan to create accounts there? (Secrets should be entered in the host dashboard, not sent in chat.)
2. **Existing data:** Should existing local tasks from `data/app.db` be migrated to the deployed Postgres database, or start production fresh?
3. **Android build:** Do you have Android Studio/JDK installed locally, or should the plan include GitHub Actions to build the APK? Is direct APK sideloading fine, or do you need Play Store distribution later?
4. **Phone security:** Is the Android app sandbox + secure token storage enough initially, or do you require an app PIN/biometric lock and/or SQLCipher-encrypted local database from day one?
5. **Old product plan:** Should the existing local `plan.md` product roadmap also be committed as a tracked file (for example `PRODUCT_PLAN.md`) so it is available on all devices?
