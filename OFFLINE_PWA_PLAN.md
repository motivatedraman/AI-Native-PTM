# Nexus OS — Offline PWA & Sync Plan

**Status:** proposed — PWA-first recommendation

**Baseline:** `main` at `7ba0c9b`
**Supersedes:** `OFFLINE_MOBILE_PLAN.md` (Capacitor/SQLite approach)

## 1. Decision update: PWA instead of native app

The requirement is the **feature** — reliable offline use — not a native/store app. For that, a PWA is the better fit:

- Same React/Vite app; no separate mobile codebase.
- Installable on Android Chrome from the browser (`Install app` / `Add to Home screen`).
- Works offline after one online visit/login.
- No Android Studio, Gradle, APK signing, or Play Store.
- Automatically gives the laptop/browser the same offline capability too.
- Works on top of the existing FastAPI backend on Render HTTPS.

**Trade-off:** PWA storage is **IndexedDB**, not SQLite. For a personal task manager this is fully sufficient. If native SQLite/background capabilities are ever needed, Capacitor can wrap the same PWA code and swap the storage adapter later without rewriting the app or sync API.

### Confirmed decisions

- **PWA local-first**; installable on Android Chrome.
- **Render + Neon accounts already exist**; deploy backend publicly on HTTPS with persistent Neon Postgres.
- Existing local data is only testing data; **fresh production database**.
- No app PIN/biometric requirement for now.
- No Android Studio/native shell needed initially.
- **Single-user**; no sharing/teams/CRDT.
- **AI online-only**; no offline AI.
- Existing product roadmap phases pause during sync foundation, then resume local-first.

## 2. Goal and success criteria

After one online deployment, login, and initial sync, Nexus OS must work through a full day with no internet:

- Open the installed PWA in airplane mode and load the app shell.
- Show cached Today, Inbox, Projects, Calendar, Kanban, Daily Log, and settings.
- Create, edit, complete, reopen, and delete tasks.
- Manage subtasks, projects, tags, due dates, priority, estimates, notes, dependencies, and recurrence that exist in the current schema.
- Run the focus timer and log time locally; survive app kill/restart/phone reboot.
- On reconnect, push local changes and pull server changes automatically; no duplicate tasks or double-counted minutes.
- Show sync state clearly: Offline / Pending / Syncing / Synced / Conflict + last sync time.
- Keep existing web app/API behavior working.

## 3. Explicit non-goals for this track

Do not build yet:

- Native Android/iOS app, Capacitor, SQLite on device, Play Store/TestFlight.
- iOS-specific PWA polish (Android Chrome PWA first; standard PWA should still work elsewhere).
- Offline AI / local LLM.
- Background sync while the browser/PWA is fully closed. Sync runs on app start/resume, online event, debounced local changes, and manual "Sync now".
- Multi-user, sharing, attachments, collaboration.
- CRDT/event-sourcing sync framework.
- Syncing SQLite/IndexedDB files via Dropbox/Syncthing; sync records via API.

## 4. Architecture

### 4.1 Hosting (Render + Neon)

- Deploy the existing FastAPI backend on Render at a public HTTPS URL.
- Set `DATABASE_URL` to Neon Postgres; start with a fresh production DB.
- Configure `AUTH_USERNAME`, `AUTH_PASSWORD`, `JWT_SECRET`, and optional AI keys via Render secrets. Never commit secrets.
- Ensure `render.yaml` / build uses `./build.sh` and serves `frontend/dist` from FastAPI.
- HTTPS is required for service workers and PWA installation; Render provides it.
- Render free services may spin down; sync retries must tolerate a slow cold start. Neon keeps data persistent.
- Run Alembic migrations for every deploy and verify persistence across a Render restart/redeploy.

### 4.2 PWA shell

- Add a Web App Manifest: name, short name, theme/background colors, `display: standalone`, icons (192/512 + maskable).
- Add a service worker that precaches the built app shell/assets and serves navigation fallback to `index.html`.
- API calls are **not** served stale from the service worker; data comes from IndexedDB + sync.
- Add an obvious "Update available" / reload prompt when a new service worker version is ready.
- Use `vite-plugin-pwa` or an equivalent small Vite PWA setup.
- Request persistent browser storage with `navigator.storage.persist()` where available; document that clearing site data removes local cache and should only happen after sync/export.

Suggested install path on Android: Chrome → menu → **Install app** / **Add to Home screen**. No APK or Android Studio needed.

### 4.3 Local-first data layer (all clients)

One unified data path for web and installed PWA:

```text
React views/components
        │
        ▼
Frontend core data facade (current `api` methods for core entities)
        │
        ▼
IndexedDB (mirror tables + outbox + sync state + conflicts)
        │
        ▼
Sync engine ──HTTPS──▶ /api/sync/push + /api/sync/snapshot
                                  │
                                  ▼
                           FastAPI + Neon Postgres
```

- All core reads/writes go through IndexedDB first; UI never waits for network.
- Web is local-first too, so offline works on laptop/browser without a separate adapter.
- AI, login, and online-only features use direct HTTP; they fail gracefully offline.
- Components keep numeric local IDs; sync uses UUID `sync_id` (see 4.5).
- Use Dexie (or a small IndexedDB wrapper) and keep schemas versioned.

### 4.4 IndexedDB stores

```text
projects, tags, tasks, task_tags, subtasks, task_dependencies,
focus_sessions, user_settings, quote_cache

outbox:
  op_id (UUID), entity, sync_id, base_version, action, payload_json,
  created_at, attempts, last_error, state

conflicts:
  op_id, entity, sync_id, local_payload, server_row, detected_at

sync_state:
  snapshot_version, last_sync_at, device_id, last_error
```

Local SQLite is not used. IndexedDB is the device database; the server remains the durable source of truth/backup.

### 4.5 Identity and metadata

- Local numeric `id` remains what React components use.
- `sync_id` is a stable UUID shared across devices/server.
- `server_id` optional server integer ID.
- `version` server version for conflict detection.
- `deleted_at` tombstone timestamp.

Outbox payloads and relations use `sync_id`, never local integers. Server keeps integer primary keys internally and resolves relations via `sync_id`.

### 4.6 Sync protocol

Server endpoints:

- `GET /api/sync/snapshot`
  - Returns all syncable rows for the single authenticated user + `snapshot_version`.
  - Includes tombstones/deleted identifiers.
  - Excludes heavy server-only audit logs unless needed offline.
- `POST /api/sync/push`
  - Batch operations with `op_id`, `entity`, `sync_id`, `base_version`, `action`, `payload`.
  - Idempotent per `op_id` via persistent `sync_operations`, so retries never duplicate tasks/minutes.
  - Rejects stale `base_version` with conflict + current server row (no silent overwrite).
  - Returns per-op results: accepted with version/server id, conflict, or validation error.
  - Resolves projects, parent tasks, tags, dependencies via `sync_id`.
- V1 pull is full snapshot (personal data small). Add delta cursor only if payload size demands it.

Sync cycle:

1. Local edit → write IndexedDB row + outbox in one transaction.
2. Push outbox in creation order when online.
3. Accepted ops update local version/server_id and remove outbox row; conflicts go to `conflicts`.
4. Pull snapshot; upsert server rows by `sync_id`; never overwrite rows with pending local changes.
5. Remove clean local rows absent from snapshot; update `last_sync_at`; refresh UI.
6. Triggers: app start/resume, `online` event, debounced local changes, manual "Sync now".

### 4.7 Deletes and conflicts

- Soft-delete with `deleted_at` so tombstones propagate.
- Project delete unlinks tasks; tag delete unlinks joins.
- No silent overwrite. Task conflicts offer:
  - keep local (re-push against newer base version)
  - keep server
  - keep both (duplicate as new task)
- Settings can use explicit last-write-wins with visible notice.
- Never destroy local data before a conflict decision or safe copy.

### 4.8 Offline auth and AI

- First sign-in requires network; cache username/profile and token.
- On offline cold start, skip `/api/me` and open with cached profile/data.
- If token expires later, remain usable offline; ask for online sign-in only when sync needs auth; never clear local data.
- Offline capture creates tasks locally with raw title + deterministic heuristics.
- AI parse/enrich/decompose/plan/chat/review controls show "Available when online"; no queued AI requests.
- Cached daily quote; online AI status unavailable state.

### 4.9 Syncable entity scope (v1)

- `projects`
- `tags`
- `tasks` including task_tags, project/parent links, metadata, estimate/spent
- `subtasks`
- `task_dependencies`
- `focus_sessions`
- `user_settings`
- quote cache is local-only; activity logs remain server audit (offline Daily Log derived locally; AI summary online-only)

Any future schema phase must add IndexedDB migration + sync payload/test in the same change.

## 5. Phase plan (commit-sized)

### O0 — Deploy backend + Neon

**Type:** infrastructure/setup; commit only docs/config updates if needed

- Create Render web service (or use existing) with public HTTPS URL.
- Create/use Neon database; set `DATABASE_URL` and app secrets in Render.
- Run Alembic migrations; fresh production database.
- Verify `/api/health`, login from phone over cellular, and persistence after Render redeploy.
- Record backup/restore steps for Neon.

**Acceptance:** PWA/web can reach the HTTPS API from phone off Wi-Fi; no data disappears on redeploy.

---

### O1 — Sync-ready schema

**Commit:** `feat(sync): add sync ids, versions, and tombstones`

**Scope**

- Alembic migration adding `sync_id`, `version`, `deleted_at` to syncable entities.
- Backfill UUIDs.
- Update delete endpoints to write tombstones; queries exclude deleted rows.
- Preserve existing API/frontend behavior.
- Update regression/e2e tests where needed.

**Acceptance**

- Existing local SQLite DBs upgrade with data preserved; Postgres migration smoke passes.
- Every syncable row has unique `sync_id`.
- Deletes still return correct 404/success behavior.
- Existing test suites pass.

---

### O2 — Sync API

**Commit:** `feat(sync): add idempotent push and snapshot sync endpoints`

**Scope**

- Add `sync_operations` idempotency table.
- Add `/api/sync/snapshot` and `/api/sync/push`, auth, validation, relation resolution by `sync_id`, per-operation results.
- Tests for snapshot shape, CRUD round-trip, duplicate push, stale version conflicts, tombstones, relation updates, invalid payload rollback, focus single-active invariant.

**Acceptance:** replaying a push never duplicates rows/minutes; conflicts return server row, not overwrite; snapshot reconstructs full workspace.

---

### O3 — Installable PWA shell

**Commit:** `feat(pwa): add installable PWA shell and offline app caching`

**Scope**

- Add manifest, icons, service worker precache, navigation fallback, update prompt.
- Ensure FastAPI serves manifest/service worker from root with correct scope.
- Cache app shell; no stale API caching.
- Verify install prompt/install flow in Chrome and offline shell load in DevTools.

**Acceptance:** installable Android Chrome PWA opens offline (UI shell loads; data layer comes next). Build/lint pass.

---

### O4 — IndexedDB local store and offline reads

**Commit:** `feat(offline): add IndexedDB local store and offline reads`

**Scope**

- IndexedDB schema/versioning + repository behind core `api` methods.
- Initial snapshot download after online login and periodic/sync refresh.
- Offline session/profile restore; request persistent storage.
- Mobile/browser reads from local DB; Daily Log derived locally; quote cached.
- Online-only actions clearly degrade offline.

**Acceptance:** after one online sync, airplane mode shows Today/Inbox/Projects/Calendar/Kanban/Log/settings from IndexedDB; survives refresh/relaunch.

---

### O5 — Offline writes, outbox, reconnect sync

**Commit:** `feat(sync): add offline outbox and bidirectional reconnect sync`

**Scope**

- All core mutations write IndexedDB + outbox atomically: tasks, subtasks, projects, tags, dependencies, focus sessions/time, settings.
- Sync engine push-then-pull; retry/backoff; online event/resume/manual sync.
- Top bar sync indicator: Offline / N pending / Syncing / Synced / Conflict; last sync; Sync now.
- Crash/kill mid-sync safety and idempotent retries.

**Acceptance:** offline create/edit/complete/delete/timer survive restart and sync after reconnect with no duplicates; server changes pull without overwriting pending local rows.

---

### O6 — Conflict resolution and offline-safe UX

**Commit:** `feat(sync): add conflict resolution and offline-safe UX`

**Scope**

- Conflict list/modal with keep local / keep server / keep both for tasks.
- Safe delete-vs-edit and deleted-parent handling.
- Offline banners; AI unavailable states; expired token handling without data loss.
- Simulated two-client conflict tests.

**Acceptance:** concurrent edits visible and resolvable; no silent data loss; sync resumes cleanly.

---

### O7 — PWA release verification, backup docs, and offline QA

**Commit:** `chore(pwa): verify offline PWA flow and document backup/recovery`

**Scope**

- Android Chrome install + airplane-mode full-day checklist; Chrome DevTools offline/Lighthouse PWA audit.
- IndexedDB migration tests; version upgrade test.
- Backup/recovery docs: server Neon remains source of truth; warn that clearing site data wipes local unsynced cache; include local export/import backup if needed.
- Update README/KNOWN_ISSUES with deploy/install/sync instructions.
- No secrets/build artifacts committed.

**Acceptance:** full offline/reconnect checklist passes on Android PWA; docs complete; all tests/build/lint pass.

## 6. Fit with existing product roadmap

- `plan.md` remains local/untracked product roadmap.
- Pause schema-changing product phases during O1–O7.
- After O7, resume product phases; every new feature must add IndexedDB schema migration + sync payload/test in the same phase.
- Optional pull-forward: deterministic short-syntax capture (Phase 4 of old plan) is useful offline; move earlier only with local storage + sync support.

## 7. Testing and definition of done per phase

- `backend/tests/regression_test.py` passes.
- `backend/tests/e2e_tests.py` passes against isolated seeded server.
- New sync tests for non-trivial sync/conflict logic.
- `frontend`: `npm run build` and `npx oxlint src` pass.
- Alembic migration smoke passes on SQLite + Postgres.
- PWA manifest/service worker audited; offline shell verified.
- No secrets, `.env`, `data/`, build output, or generated artifacts committed.
- Phase committed and pushed to `origin/main`.

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Sync bugs lose/duplicate tasks/time | UUID `sync_id`, atomic outbox, idempotent op IDs, conflict tests, push-before-overwrite |
| Browser clears IndexedDB / storage eviction | `navigator.storage.persist()`, installed PWA, Neon source of truth, warn users before clearing site data, sync promptly |
| Backend not reachable on reconnect | O0 deployment test from cellular; Retry/backoff handles Render cold start |
| Token expires offline | Stay usable offline, prompt login only when sync needs auth, never clear local data |
| Service worker serves stale app/API | Precache shell with versioned updates; never cache API writes/responses stale |
| Scope creep back to native/SQLite or old phases | Keep PWA track O0–O7 focused; revisit Capacitor only if real native need appears |

## 9. Remaining questions / confirmations

1. **PWA + IndexedDB approved?** It matches “I need the feature, not an app.” If yes, start with O0 deployment and O1 schema locally in parallel.
2. **Render/Neon access:** You will enter secrets in Render/Neon dashboards yourself; share only the public HTTPS API URL (and confirm service/DB created). No secrets in chat/repo.
3. **Old product plan:** should `plan.md` also be committed as `PRODUCT_PLAN.md` for access on other devices?
4. **Laptop offline:** unified local-first PWA makes browser offline work too at no extra architecture cost — OK to include, even though phone is the primary target?
