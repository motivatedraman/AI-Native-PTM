from fastapi import FastAPI, Request, status, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exceptions import RequestValidationError
import os
import sys
import traceback

# Ensure the project root (parent of backend/) is always on sys.path
# so the server works when launched from either the project root or the backend/ directory.
_project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

from backend.app.config import settings
from backend.app.database import engine, Base
from backend.app.services.auth_service import get_current_user
from backend.app.routers import (
    tasks_router,
    projects_router,
    tags_router,
    activity_router,
    ai_router,
    auth_router
)
from backend.app.routers.settings import router as settings_router
from backend.app.routers.dependencies import router as dependencies_router
from backend.app.routers.focus import router as focus_router
from backend.app.routers.quote import router as quote_router
from backend.app.routers.sync import router as sync_router

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="AI-Native Personal Task Manager API. Unified execution system with single-user authentication.",
    version="1.0.0"
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Explicit HTTP exception handlers to preserve status codes (401, 404, 422)
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None)
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"detail": jsonable_encoder(exc.errors())}
    )

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    print(f"[GLOBAL_EXCEPTION] {request.method} {request.url}: {exc}")
    traceback.print_exc()
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"}
    )

# Include Routers
app.include_router(auth_router)
app.include_router(tasks_router, dependencies=[Depends(get_current_user)])
app.include_router(projects_router, dependencies=[Depends(get_current_user)])
app.include_router(tags_router, dependencies=[Depends(get_current_user)])
app.include_router(activity_router, dependencies=[Depends(get_current_user)])
app.include_router(ai_router, dependencies=[Depends(get_current_user)])
app.include_router(settings_router, dependencies=[Depends(get_current_user)])
app.include_router(dependencies_router, dependencies=[Depends(get_current_user)])
app.include_router(focus_router, dependencies=[Depends(get_current_user)])
app.include_router(quote_router, dependencies=[Depends(get_current_user)])
app.include_router(sync_router, dependencies=[Depends(get_current_user)])

@app.on_event("startup")
def create_tables():
    """Auto-create tables on first run and ensure missing columns exist."""
    settings.validate_auth_config()

    # Import all active models so Base.metadata knows about them
    from backend.app.models import (
        Project, Tag, Subtask, ActivityLog, Task,
        TaskDependency, UserSettings, FocusSession, SyncOperation
    )
    Base.metadata.create_all(bind=engine)

    # Universal migration check for missing columns on existing tables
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
                            print(f"[Startup] Added missing column: {table_name}.{col_name}")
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
                conn.execute(text(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS ix_{table_name}_sync_id "
                    f"ON {table_name} (sync_id)"
                ))
                conn.execute(text(
                    f"CREATE INDEX IF NOT EXISTS ix_{table_name}_deleted_at "
                    f"ON {table_name} (deleted_at)"
                ))
                conn.commit()
            if "focus_sessions" in existing_tables:
                # Close older duplicates before enforcing the single-active
                # invariant with a partial unique index. This also covers
                # databases created by the boot hook instead of alembic.
                conn.execute(text("""
                    UPDATE focus_sessions
                    SET status = 'abandoned',
                        ended_at = COALESCE(ended_at, CURRENT_TIMESTAMP),
                        actual_minutes = COALESCE(actual_minutes, 0)
                    WHERE status = 'active'
                      AND id NOT IN (
                          SELECT keep_id FROM (
                              SELECT MAX(id) AS keep_id
                              FROM focus_sessions
                              WHERE status = 'active' AND deleted_at IS NULL
                              GROUP BY status
                          ) AS newest
                      )
                """))
                conn.execute(text("DROP INDEX IF EXISTS uq_focus_sessions_single_active"))
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_focus_sessions_single_active "
                    "ON focus_sessions (status) "
                    "WHERE status = 'active' AND deleted_at IS NULL"
                ))
                conn.commit()
    except Exception as ex:
        print(f"[Startup] Warning during column verification: {ex}")

    print("[Startup] Database tables ensured.")

    # Surface the dialect on every boot. If this says sqlite on a host with
    # an ephemeral filesystem, data is lost on the next deploy.
    _url = str(engine.url)
    if _url.startswith("sqlite"):
        print("[Startup] WARNING: DATABASE_URL is sqlite. On Render free (or any"
              " ephemeral filesystem) every deploy wipes the database."
              " Use a hosted Postgres URL instead.")
    else:
        print(f"[Startup] Database: {_url.split('@')[-1] if '@' in _url else 'postgres'} (persistent)")
    # Confirm AI config on startup
    from backend.app.config import settings as _cfg
    _key = _cfg.get_ai_api_key()
    _prov = _cfg.get_ai_provider()
    _mod = _cfg.get_ai_model()
    print(f"[Startup] AI provider={_prov}, model={_mod}, key={'set (' + str(len(_key)) + ' chars)' if _key else 'MISSING'}")

@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "app": settings.PROJECT_NAME,
        "database": "connected"
    }

# Serve frontend build in production if dist exists
if os.path.exists("./frontend/dist"):
    app.mount("/", StaticFiles(directory="./frontend/dist", html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=8000, reload=True)
