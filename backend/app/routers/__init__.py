from backend.app.routers.tasks import router as tasks_router
from backend.app.routers.projects import router as projects_router
from backend.app.routers.tags import router as tags_router
from backend.app.routers.activity import router as activity_router
from backend.app.routers.ai import router as ai_router
from backend.app.routers.auth import router as auth_router
from backend.app.routers.quote import router as quote_router
from backend.app.routers.sync import router as sync_router

__all__ = ["tasks_router", "projects_router", "tags_router", "activity_router", "ai_router", "auth_router", "quote_router", "sync_router"]
