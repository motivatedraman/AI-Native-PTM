"""Snapshot and idempotent push processing for offline clients."""
import logging
from typing import Any, Dict, List, Optional

from pydantic import ValidationError
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models import (
    FocusSession,
    Project,
    Subtask,
    SyncOperation,
    Tag,
    Task,
    TaskDependency,
    UserSettings,
)
from backend.app.models.tag import task_tags
from backend.app.schemas.sync import (
    FocusSessionSyncData,
    ProjectSyncData,
    SubtaskSyncData,
    SyncOperationRequest,
    SyncPushRequest,
    TagSyncData,
    TaskDependencySyncData,
    TaskSyncData,
    UserSettingsSyncData,
    normalize_uuid,
)
from backend.app.services.npt import as_utc, utcnow

logger = logging.getLogger(__name__)

ENTITY_MODELS = {
    "project": Project,
    "tag": Tag,
    "task": Task,
    "subtask": Subtask,
    "task_dependency": TaskDependency,
    "focus_session": FocusSession,
    "user_settings": UserSettings,
}
DATA_MODELS = {
    "project": ProjectSyncData,
    "tag": TagSyncData,
    "task": TaskSyncData,
    "subtask": SubtaskSyncData,
    "task_dependency": TaskDependencySyncData,
    "focus_session": FocusSessionSyncData,
    "user_settings": UserSettingsSyncData,
}


class OpRejected(Exception):
    """Operation failed validation or business rules; nothing was changed."""


class OpConflict(Exception):
    """Operation was based on stale or absent server state."""

    def __init__(self, server: Optional[Dict[str, Any]] = None, error: str = "Version conflict"):
        super().__init__(error)
        self.server = server
        self.error = error


def _iso(value) -> Optional[str]:
    return as_utc(value).isoformat() if value is not None else None


# ─── Serialization ───────────────────────────────────────────

def _serialize_project(row: Project) -> Dict[str, Any]:
    return {
        "sync_id": row.sync_id,
        "version": row.version,
        "deleted_at": _iso(row.deleted_at),
        "name": row.name,
        "description": row.description,
        "color": row.color,
        "category": row.category,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _serialize_tag(row: Tag) -> Dict[str, Any]:
    return {
        "sync_id": row.sync_id,
        "version": row.version,
        "deleted_at": _iso(row.deleted_at),
        "name": row.name,
        "color": row.color,
        "created_at": _iso(row.created_at),
    }


def _serialize_task(
    row: Task,
    project_sync_id: Optional[str],
    parent_sync_id: Optional[str],
    tag_sync_ids: List[str],
) -> Dict[str, Any]:
    return {
        "sync_id": row.sync_id,
        "version": row.version,
        "deleted_at": _iso(row.deleted_at),
        "title": row.title,
        "description": row.description,
        "status": row.status,
        "priority": row.priority,
        "due_date": _iso(row.due_date),
        "estimated_minutes": row.estimated_minutes,
        "spent_minutes": row.spent_minutes,
        "category": row.category,
        "project_sync_id": project_sync_id,
        "parent_task_sync_id": parent_sync_id,
        "tag_sync_ids": tag_sync_ids,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "completed_at": _iso(row.completed_at),
        "ai_metadata": row.ai_metadata,
    }


def _serialize_subtask(row: Subtask, task_sync_id: Optional[str]) -> Dict[str, Any]:
    return {
        "sync_id": row.sync_id,
        "version": row.version,
        "deleted_at": _iso(row.deleted_at),
        "task_sync_id": task_sync_id,
        "title": row.title,
        "is_completed": row.is_completed,
        "order": row.order,
        "created_at": _iso(row.created_at),
    }


def _serialize_dependency(
    row: TaskDependency,
    task_sync_id: Optional[str],
    depends_on_sync_id: Optional[str],
) -> Dict[str, Any]:
    return {
        "sync_id": row.sync_id,
        "version": row.version,
        "deleted_at": _iso(row.deleted_at),
        "task_sync_id": task_sync_id,
        "depends_on_sync_id": depends_on_sync_id,
        "created_at": _iso(row.created_at),
    }


def _serialize_focus(row: FocusSession, task_sync_id: Optional[str]) -> Dict[str, Any]:
    return {
        "sync_id": row.sync_id,
        "version": row.version,
        "deleted_at": _iso(row.deleted_at),
        "task_sync_id": task_sync_id,
        "planned_minutes": row.planned_minutes,
        "actual_minutes": row.actual_minutes,
        "status": row.status,
        "break_taken": row.break_taken,
        "started_at": _iso(row.started_at),
        "ended_at": _iso(row.ended_at),
    }


def _serialize_settings(row: UserSettings) -> Dict[str, Any]:
    return {
        "sync_id": row.sync_id,
        "version": row.version,
        "deleted_at": _iso(row.deleted_at),
        "available_start_hour": row.available_start_hour,
        "available_end_hour": row.available_end_hour,
        "daily_chunks": row.daily_chunks,
        "timezone": row.timezone,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _sync_id_for_pk(db: Session, model, pk: Optional[int]) -> Optional[str]:
    if pk is None:
        return None
    value = db.query(model.sync_id).filter(model.id == pk).scalar()
    return value


def _task_tag_sync_ids(db: Session, task_id: int) -> List[str]:
    rows = (
        db.query(Tag.id, Tag.sync_id)
        .join(task_tags, task_tags.c.tag_id == Tag.id)
        .filter(task_tags.c.task_id == task_id, Tag.deleted_at.is_(None))
        .order_by(Tag.id)
        .all()
    )
    return [sync_id for _, sync_id in rows]


def serialize_entity(db: Session, entity: str, row) -> Dict[str, Any]:
    if entity == "project":
        return _serialize_project(row)
    if entity == "tag":
        return _serialize_tag(row)
    if entity == "task":
        return _serialize_task(
            row,
            _sync_id_for_pk(db, Project, row.project_id),
            _sync_id_for_pk(db, Task, row.parent_task_id),
            _task_tag_sync_ids(db, row.id),
        )
    if entity == "subtask":
        return _serialize_subtask(row, _sync_id_for_pk(db, Task, row.task_id))
    if entity == "task_dependency":
        return _serialize_dependency(
            row,
            _sync_id_for_pk(db, Task, row.task_id),
            _sync_id_for_pk(db, Task, row.depends_on_id),
        )
    if entity == "focus_session":
        return _serialize_focus(row, _sync_id_for_pk(db, Task, row.task_id))
    if entity == "user_settings":
        return _serialize_settings(row)
    raise OpRejected(f"Unknown entity: {entity}")


def _ensure_default_settings(db: Session) -> None:
    row = db.query(UserSettings).filter(
        UserSettings.user_key == "default",
        UserSettings.deleted_at.is_(None),
    ).first()
    if row is None:
        db.add(UserSettings(user_key="default"))
        db.commit()


def build_snapshot(db: Session) -> Dict[str, Any]:
    """Every syncable row, including tombstones, keyed by sync_id."""
    _ensure_default_settings(db)

    projects = db.query(Project).order_by(Project.id).all()
    tags = db.query(Tag).order_by(Tag.id).all()
    tasks = db.query(Task).order_by(Task.id).all()
    subtasks = db.query(Subtask).order_by(Subtask.id).all()
    dependencies = db.query(TaskDependency).order_by(TaskDependency.id).all()
    sessions = db.query(FocusSession).order_by(FocusSession.id).all()
    settings = db.query(UserSettings).order_by(UserSettings.id).all()

    project_map = {p.id: p.sync_id for p in projects}
    tag_map = {t.id: t.sync_id for t in tags}
    active_tag_ids = {t.id for t in tags if t.deleted_at is None}
    task_map = {t.id: t.sync_id for t in tasks}

    tags_by_task: Dict[int, List[str]] = {}
    for task_id, tag_id in db.query(task_tags.c.task_id, task_tags.c.tag_id).all():
        if tag_id in active_tag_ids:
            tags_by_task.setdefault(task_id, []).append(tag_map[tag_id])
    for values in tags_by_task.values():
        values.sort()

    return {
        "schema_version": 1,
        "server_time": _iso(utcnow()),
        "projects": [_serialize_project(row) for row in projects],
        "tags": [_serialize_tag(row) for row in tags],
        "tasks": [
            _serialize_task(
                row,
                project_map.get(row.project_id),
                task_map.get(row.parent_task_id),
                tags_by_task.get(row.id, []),
            )
            for row in tasks
        ],
        "subtasks": [
            _serialize_subtask(row, task_map.get(row.task_id)) for row in subtasks
        ],
        "task_dependencies": [
            _serialize_dependency(
                row,
                task_map.get(row.task_id),
                task_map.get(row.depends_on_id),
            )
            for row in dependencies
        ],
        "focus_sessions": [
            _serialize_focus(row, task_map.get(row.task_id)) for row in sessions
        ],
        "user_settings": [_serialize_settings(row) for row in settings],
    }


# ─── Validation and relation resolution ──────────────────────

def _parse_data(op: SyncOperationRequest):
    try:
        return DATA_MODELS[op.entity].model_validate(op.data)
    except ValidationError as exc:
        parts = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err.get("loc", ()))
            parts.append(f"{loc}: {err.get('msg', 'invalid')}" if loc else err.get("msg", "invalid"))
        raise OpRejected("Invalid data: " + "; ".join(parts))


def _reject_null(fields: Dict[str, Any], names) -> None:
    for name in names:
        if name in fields and fields[name] is None:
            raise OpRejected(f"{name} cannot be null")


def _relation_sync_id(value: str, label: str) -> str:
    try:
        return normalize_uuid(value)
    except (ValueError, AttributeError, TypeError):
        raise OpRejected(f"Invalid {label}")


def _resolve_active(db: Session, model, raw_sync_id: str, label: str):
    sync_id = _relation_sync_id(raw_sync_id, label)
    row = db.query(model).filter(
        model.sync_id == sync_id,
        model.deleted_at.is_(None),
    ).first()
    if row is None:
        raise OpRejected(f"{label} not found")
    return row


def _resolve_optional_active(db: Session, model, raw_sync_id: Optional[str], label: str):
    if raw_sync_id is None:
        return None
    return _resolve_active(db, model, raw_sync_id, label)


def _check_project_name(db: Session, name: str, exclude_id: Optional[int] = None) -> None:
    query = db.query(Project.id).filter(
        Project.name.ilike(name),
        Project.deleted_at.is_(None),
    )
    if exclude_id is not None:
        query = query.filter(Project.id != exclude_id)
    if query.first():
        raise OpRejected("Project with this name already exists")


def _check_tag_name(db: Session, name: str, exclude_id: Optional[int] = None) -> None:
    query = db.query(Tag.id).filter(
        Tag.name.ilike(name),
        Tag.deleted_at.is_(None),
    )
    if exclude_id is not None:
        query = query.filter(Tag.id != exclude_id)
    if query.first():
        raise OpRejected("Tag with this name already exists")


def _resolve_tags(db: Session, raw_values: Optional[List[str]]) -> List[Tag]:
    if raw_values is None:
        return []
    tags: List[Tag] = []
    seen = set()
    for raw in raw_values:
        sync_id = _relation_sync_id(raw, "tag_sync_ids")
        if sync_id in seen:
            continue
        seen.add(sync_id)
        tag = db.query(Tag).filter(
            Tag.sync_id == sync_id,
            Tag.deleted_at.is_(None),
        ).first()
        if tag is None:
            raise OpRejected("Tag not found")
        tags.append(tag)
    return tags


def _validate_parent_cycle(db: Session, task: Optional[Task], parent: Task) -> None:
    if task is not None and task.id == parent.id:
        raise OpRejected("Task cannot be its own parent")
    seen = {parent.id}
    if task is not None:
        seen.add(task.id)
    current = parent
    while current.parent_task_id is not None:
        parent_id = current.parent_task_id
        if parent_id in seen:
            raise OpRejected("Parent task would create a cycle")
        seen.add(parent_id)
        current = db.query(Task).filter(
            Task.id == parent_id,
            Task.deleted_at.is_(None),
        ).first()
        if current is None:
            break


def _dependency_cycle(
    db: Session,
    task_id: int,
    depends_on_id: int,
    exclude_dependency_id: Optional[int] = None,
) -> bool:
    visited = set()
    queue = [depends_on_id]
    while queue:
        current = queue.pop(0)
        if current == task_id:
            return True
        if current in visited:
            continue
        visited.add(current)
        query = db.query(TaskDependency).filter(
            TaskDependency.task_id == current,
            TaskDependency.deleted_at.is_(None),
        )
        if exclude_dependency_id is not None:
            query = query.filter(TaskDependency.id != exclude_dependency_id)
        for dep in query.all():
            queue.append(dep.depends_on_id)
    return False


def _check_duplicate_dependency(
    db: Session,
    task_id: int,
    depends_on_id: int,
    exclude_id: Optional[int] = None,
) -> None:
    query = db.query(TaskDependency.id).filter(
        TaskDependency.task_id == task_id,
        TaskDependency.depends_on_id == depends_on_id,
        TaskDependency.deleted_at.is_(None),
    )
    if exclude_id is not None:
        query = query.filter(TaskDependency.id != exclude_id)
    if query.first():
        raise OpRejected("Dependency already exists")


# ─── Delete/tombstone side effects ───────────────────────────

def _tombstone(db: Session, entity: str, row, now) -> None:
    if entity == "project":
        for task in db.query(Task).filter(
            Task.project_id == row.id, Task.deleted_at.is_(None)
        ).all():
            task.project_id = None
            task.updated_at = now

    elif entity == "tag":
        tasks = (
            db.query(Task)
            .join(task_tags, task_tags.c.task_id == Task.id)
            .filter(Task.deleted_at.is_(None), task_tags.c.tag_id == row.id)
            .all()
        )
        for task in tasks:
            task.tags = [t for t in task.tags if t.id != row.id]
            task.updated_at = now

    elif entity == "task":
        for subtask in db.query(Subtask).filter(
            Subtask.task_id == row.id, Subtask.deleted_at.is_(None)
        ).all():
            subtask.soft_delete(now)
        for dep in db.query(TaskDependency).filter(
            TaskDependency.deleted_at.is_(None),
            or_(
                TaskDependency.task_id == row.id,
                TaskDependency.depends_on_id == row.id,
            ),
        ).all():
            dep.soft_delete(now)
        for child in db.query(Task).filter(
            Task.parent_task_id == row.id, Task.deleted_at.is_(None)
        ).all():
            child.parent_task_id = None
            child.updated_at = now
        for session in db.query(FocusSession).filter(
            FocusSession.task_id == row.id, FocusSession.deleted_at.is_(None)
        ).all():
            session.task_id = None
        row.tags.clear()

    row.soft_delete(now)


# ─── Entity creates/updates ──────────────────────────────────

def _apply_project(db: Session, op: SyncOperationRequest, row: Optional[Project]) -> Project:
    data = _parse_data(op)
    fields = data.model_dump(exclude_unset=True)
    _reject_null(fields, ("name", "color", "category"))
    if "name" in fields:
        fields["name"] = fields["name"].strip()
        if not fields["name"]:
            raise OpRejected("Project name cannot be empty")

    now = utcnow()
    if row is None:
        if "name" not in fields:
            raise OpRejected("Project name is required")
        _check_project_name(db, fields["name"])
        row = Project(
            sync_id=op.sync_id,
            name=fields["name"],
            description=fields.get("description"),
            color=fields.get("color") or "#6366f1",
            category=fields.get("category") or "General",
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        return row

    if "name" in fields:
        _check_project_name(db, fields["name"], exclude_id=row.id)
        row.name = fields["name"]
    if "description" in fields:
        row.description = fields["description"]
    if "color" in fields:
        row.color = fields["color"]
    if "category" in fields:
        row.category = fields["category"]
    row.updated_at = now
    return row


def _apply_tag(db: Session, op: SyncOperationRequest, row: Optional[Tag]) -> Tag:
    data = _parse_data(op)
    fields = data.model_dump(exclude_unset=True)
    _reject_null(fields, ("name", "color"))
    if "name" in fields:
        fields["name"] = fields["name"].strip()
        if not fields["name"]:
            raise OpRejected("Tag name cannot be empty")

    if row is None:
        if "name" not in fields:
            raise OpRejected("Tag name is required")
        _check_tag_name(db, fields["name"])
        row = Tag(
            sync_id=op.sync_id,
            name=fields["name"],
            color=fields.get("color") or "#64748b",
            created_at=utcnow(),
        )
        db.add(row)
        return row

    if "name" in fields:
        _check_tag_name(db, fields["name"], exclude_id=row.id)
        row.name = fields["name"]
    if "color" in fields:
        row.color = fields["color"]
    return row


def _apply_task(db: Session, op: SyncOperationRequest, row: Optional[Task]) -> Task:
    data = _parse_data(op)
    fields = data.model_dump(exclude_unset=True)
    _reject_null(fields, ("title", "status", "priority", "spent_minutes", "category"))
    if "title" in fields:
        fields["title"] = fields["title"].strip()
        if not fields["title"]:
            raise OpRejected("Title cannot be empty")

    project = None
    if fields.get("project_sync_id") is not None:
        project = _resolve_active(db, Project, fields["project_sync_id"], "Project")
    parent = None
    if fields.get("parent_task_sync_id") is not None:
        parent = _resolve_active(db, Task, fields["parent_task_sync_id"], "Parent task")
        if row is None and parent.sync_id == op.sync_id:
            raise OpRejected("Task cannot be its own parent")
        _validate_parent_cycle(db, row, parent)

    tags = None
    if "tag_sync_ids" in fields:
        tags = _resolve_tags(db, fields["tag_sync_ids"])

    for key in ("due_date", "completed_at"):
        if fields.get(key) is not None:
            fields[key] = as_utc(fields[key])

    now = utcnow()
    if row is None:
        if "title" not in fields:
            raise OpRejected("Title is required")
        status = fields.get("status") or "inbox"
        completed_at = fields.get("completed_at")
        if "completed_at" not in fields and status == "done":
            completed_at = now
        row = Task(
            sync_id=op.sync_id,
            title=fields["title"],
            description=fields.get("description"),
            status=status,
            priority=fields.get("priority") or "medium",
            due_date=fields.get("due_date"),
            estimated_minutes=fields.get("estimated_minutes"),
            spent_minutes=fields.get("spent_minutes", 0),
            category=fields.get("category") or "Personal",
            project_id=project.id if project else None,
            parent_task_id=parent.id if parent else None,
            ai_metadata=fields.get("ai_metadata"),
            completed_at=completed_at,
            created_at=now,
            updated_at=now,
        )
        row.tags = tags or []
        db.add(row)
        return row

    old_status = row.status
    if "title" in fields:
        row.title = fields["title"]
    for key in (
        "description",
        "priority",
        "estimated_minutes",
        "spent_minutes",
        "category",
        "ai_metadata",
    ):
        if key in fields:
            setattr(row, key, fields[key])
    if "status" in fields:
        row.status = fields["status"]
    if "due_date" in fields:
        row.due_date = fields["due_date"]
    if "project_sync_id" in fields:
        row.project_id = project.id if project else None
    if "parent_task_sync_id" in fields:
        row.parent_task_id = parent.id if parent else None
    if tags is not None:
        row.tags = tags
    if "completed_at" in fields:
        row.completed_at = fields["completed_at"]
    elif row.status != old_status:
        if row.status == "done":
            row.completed_at = now
        else:
            row.completed_at = None
    row.updated_at = now
    return row


def _apply_subtask(db: Session, op: SyncOperationRequest, row: Optional[Subtask]) -> Subtask:
    data = _parse_data(op)
    fields = data.model_dump(exclude_unset=True)
    _reject_null(fields, ("task_sync_id", "title", "is_completed", "order"))
    if "title" in fields:
        fields["title"] = fields["title"].strip()
        if not fields["title"]:
            raise OpRejected("Subtask title cannot be empty")

    if row is None:
        if "task_sync_id" not in fields:
            raise OpRejected("task_sync_id is required")
        if "title" not in fields:
            raise OpRejected("Subtask title is required")
        task = _resolve_active(db, Task, fields["task_sync_id"], "Task")
        row = Subtask(
            sync_id=op.sync_id,
            task_id=task.id,
            title=fields["title"],
            is_completed=fields.get("is_completed", False),
            order=fields.get("order", 0),
            created_at=utcnow(),
        )
        db.add(row)
        return row

    if "task_sync_id" in fields:
        task = _resolve_active(db, Task, fields["task_sync_id"], "Task")
        row.task_id = task.id
    if "title" in fields:
        row.title = fields["title"]
    if "is_completed" in fields:
        row.is_completed = fields["is_completed"]
    if "order" in fields:
        row.order = fields["order"]
    return row


def _validate_dependency_pair(
    db: Session,
    task_id: int,
    depends_on_id: int,
    exclude_id: Optional[int] = None,
) -> None:
    if task_id == depends_on_id:
        raise OpRejected("Task cannot depend on itself")
    _check_duplicate_dependency(db, task_id, depends_on_id, exclude_id=exclude_id)
    if _dependency_cycle(db, task_id, depends_on_id, exclude_dependency_id=exclude_id):
        raise OpRejected("Adding this dependency would create a circular reference")


def _apply_dependency(
    db: Session, op: SyncOperationRequest, row: Optional[TaskDependency]
) -> TaskDependency:
    data = _parse_data(op)
    fields = data.model_dump(exclude_unset=True)
    _reject_null(fields, ("task_sync_id", "depends_on_sync_id"))

    if row is None:
        if "task_sync_id" not in fields or "depends_on_sync_id" not in fields:
            raise OpRejected("task_sync_id and depends_on_sync_id are required")
        task = _resolve_active(db, Task, fields["task_sync_id"], "Task")
        depends_on = _resolve_active(db, Task, fields["depends_on_sync_id"], "Blocking task")
        _validate_dependency_pair(db, task.id, depends_on.id)
        row = TaskDependency(
            sync_id=op.sync_id,
            task_id=task.id,
            depends_on_id=depends_on.id,
            created_at=utcnow(),
        )
        db.add(row)
        return row

    if "task_sync_id" in fields or "depends_on_sync_id" in fields:
        task_id = row.task_id
        depends_on_id = row.depends_on_id
        if "task_sync_id" in fields:
            task = _resolve_active(db, Task, fields["task_sync_id"], "Task")
            task_id = task.id
        if "depends_on_sync_id" in fields:
            depends_on = _resolve_active(db, Task, fields["depends_on_sync_id"], "Blocking task")
            depends_on_id = depends_on.id
        _validate_dependency_pair(db, task_id, depends_on_id, exclude_id=row.id)
        row.task_id = task_id
        row.depends_on_id = depends_on_id
    return row


def _active_focus_conflict(db: Session, exclude_id: Optional[int] = None) -> None:
    query = db.query(FocusSession).filter(
        FocusSession.status == "active",
        FocusSession.deleted_at.is_(None),
    )
    if exclude_id is not None:
        query = query.filter(FocusSession.id != exclude_id)
    other = query.first()
    if other is not None:
        raise OpConflict(
            server=serialize_entity(db, "focus_session", other),
            error="An active focus session already exists",
        )


def _apply_focus(
    db: Session, op: SyncOperationRequest, row: Optional[FocusSession]
) -> FocusSession:
    data = _parse_data(op)
    fields = data.model_dump(exclude_unset=True)
    _reject_null(fields, ("planned_minutes", "status", "break_taken", "started_at"))
    for key in ("started_at", "ended_at"):
        if fields.get(key) is not None:
            fields[key] = as_utc(fields[key])

    now = utcnow()
    if row is None:
        if "planned_minutes" not in fields:
            raise OpRejected("planned_minutes is required")
        status = fields.get("status") or "active"
        task = None
        if fields.get("task_sync_id") is not None:
            task = _resolve_active(db, Task, fields["task_sync_id"], "Task")
        if status == "active":
            if fields.get("ended_at") is not None:
                raise OpRejected("Active focus session cannot have ended_at")
            _active_focus_conflict(db)
            actual_minutes = fields.get("actual_minutes")
            ended_at = None
        else:
            actual_minutes = fields.get("actual_minutes")
            if actual_minutes is None:
                actual_minutes = 0
            ended_at = fields.get("ended_at") or now
            if task is not None and actual_minutes > 0:
                task.spent_minutes = (task.spent_minutes or 0) + actual_minutes
                task.updated_at = now

        row = FocusSession(
            sync_id=op.sync_id,
            task_id=task.id if task else None,
            planned_minutes=fields["planned_minutes"],
            actual_minutes=actual_minutes,
            status=status,
            break_taken=fields.get("break_taken", False),
            started_at=fields.get("started_at") or now,
            ended_at=ended_at,
        )
        db.add(row)
        return row

    old_status = row.status
    old_actual = row.actual_minutes or 0
    old_task_id = row.task_id
    new_status = fields.get("status", old_status)
    if old_status != "active" and new_status == "active":
        raise OpRejected("Ended focus session cannot be reactivated")

    if "task_sync_id" in fields:
        if fields["task_sync_id"] is None:
            new_task_id = None
        else:
            task = _resolve_active(db, Task, fields["task_sync_id"], "Task")
            new_task_id = task.id
    else:
        new_task_id = old_task_id
    if old_status != "active" and new_task_id != old_task_id:
        raise OpRejected("Cannot change task on an ended focus session")

    if new_status == "active":
        if fields.get("ended_at") is not None:
            raise OpRejected("Active focus session cannot have ended_at")
        _active_focus_conflict(db, exclude_id=row.id)

    if "task_sync_id" in fields:
        row.task_id = new_task_id
    if "planned_minutes" in fields:
        row.planned_minutes = fields["planned_minutes"]
    if "break_taken" in fields:
        row.break_taken = fields["break_taken"]
    if "started_at" in fields:
        row.started_at = fields["started_at"]
    row.status = new_status

    if new_status == "active":
        if "actual_minutes" in fields:
            row.actual_minutes = fields["actual_minutes"]
        if "ended_at" in fields:
            row.ended_at = None
        return row

    actual_minutes = fields.get("actual_minutes", row.actual_minutes)
    if actual_minutes is None:
        actual_minutes = 0
    row.actual_minutes = actual_minutes

    if old_status == "active":
        row.ended_at = fields.get("ended_at") or now
        minutes_delta = actual_minutes
    else:
        if "ended_at" in fields:
            row.ended_at = fields.get("ended_at") or now
        minutes_delta = actual_minutes - old_actual

    target_task_id = new_task_id if "task_sync_id" in fields else old_task_id
    if minutes_delta != 0 and target_task_id is not None:
        task = db.query(Task).filter(
            Task.id == target_task_id,
            Task.deleted_at.is_(None),
        ).first()
        if task is not None:
            new_spent = max(0, (task.spent_minutes or 0) + minutes_delta)
            if new_spent != task.spent_minutes:
                task.spent_minutes = new_spent
                task.updated_at = now
    return row


def _apply_user_settings(
    db: Session, op: SyncOperationRequest, row: Optional[UserSettings]
) -> UserSettings:
    data = _parse_data(op)
    fields = data.model_dump(exclude_unset=True)
    _reject_null(fields, ("available_start_hour", "available_end_hour", "timezone"))
    if "timezone" in fields:
        fields["timezone"] = fields["timezone"].strip()
        if not fields["timezone"]:
            raise OpRejected("timezone cannot be empty")

    now = utcnow()
    if row is None:
        existing = db.query(UserSettings).filter(
            UserSettings.user_key == "default",
            UserSettings.deleted_at.is_(None),
        ).first()
        if existing is not None:
            raise OpConflict(
                server=serialize_entity(db, "user_settings", existing),
                error="User settings already exist",
            )
        row = UserSettings(
            sync_id=op.sync_id,
            user_key="default",
            available_start_hour=fields.get("available_start_hour", 6),
            available_end_hour=fields.get("available_end_hour", 22),
            daily_chunks=fields.get("daily_chunks"),
            timezone=fields.get("timezone") or "Asia/Kathmandu",
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        return row

    for key in ("available_start_hour", "available_end_hour", "timezone", "daily_chunks"):
        if key in fields:
            setattr(row, key, fields[key])
    row.updated_at = now
    return row


APPLY_FUNCTIONS = {
    "project": _apply_project,
    "tag": _apply_tag,
    "task": _apply_task,
    "subtask": _apply_subtask,
    "task_dependency": _apply_dependency,
    "focus_session": _apply_focus,
    "user_settings": _apply_user_settings,
}


# ─── Push transaction processing ─────────────────────────────

def _apply_operation(db: Session, op: SyncOperationRequest):
    model = ENTITY_MODELS[op.entity]
    row = db.query(model).filter(model.sync_id == op.sync_id).with_for_update().first()

    if op.action == "delete":
        if op.data:
            raise OpRejected("Delete operation must not include data")
        if row is None:
            raise OpConflict(None, "Entity not found")
        if op.base_version != row.version:
            raise OpConflict(serialize_entity(db, op.entity, row))
        if row.deleted_at is not None:
            return row
        _tombstone(db, op.entity, row, utcnow())
        db.flush()
        return row

    if row is None:
        if op.base_version != 0:
            raise OpConflict(None, "Entity not found")
        row = APPLY_FUNCTIONS[op.entity](db, op, None)
    else:
        if op.base_version != row.version:
            raise OpConflict(serialize_entity(db, op.entity, row))
        if row.deleted_at is not None:
            raise OpConflict(serialize_entity(db, op.entity, row), "Entity was deleted")
        APPLY_FUNCTIONS[op.entity](db, op, row)

    if op.entity == "focus_session":
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            active = db.query(FocusSession).filter(
                FocusSession.status == "active",
                FocusSession.deleted_at.is_(None),
            ).first()
            raise OpConflict(
                serialize_entity(db, "focus_session", active) if active else None,
                "An active focus session already exists",
            )
    else:
        db.flush()
    return row


def _make_result(
    op: SyncOperationRequest,
    status: str,
    version: Optional[int] = None,
    server: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "op_id": op.op_id,
        "entity": op.entity,
        "sync_id": op.sync_id,
        "action": op.action,
        "status": status,
        "version": version,
        "server": server,
        "error": error,
        "replayed": False,
    }


def _replay_result(record: SyncOperation) -> Dict[str, Any]:
    stored = dict(record.response or {})
    stored["replayed"] = True
    return stored


def _integrity_message(exc: IntegrityError) -> str:
    raw = str(getattr(exc, "orig", exc))
    if "uq_focus_sessions_single_active" in raw or "focus_sessions.status" in raw:
        return "An active focus session already exists"
    if "uq_projects_name_active" in raw or "projects.name" in raw:
        return "Project with this name already exists"
    if "uq_tags_name_active" in raw or "tags.name" in raw:
        return "Tag with this name already exists"
    if "uq_user_settings_user_key_active" in raw or "user_settings.user_key" in raw:
        return "User settings already exist"
    if "sync_id" in raw:
        return "Entity sync_id already exists"
    return "Database constraint rejected the operation"


def _record_result(
    db: Session,
    payload: SyncPushRequest,
    op: SyncOperationRequest,
    result: Dict[str, Any],
) -> Dict[str, Any]:
    db.add(SyncOperation(
        op_id=op.op_id,
        device_id=payload.device_id,
        entity=op.entity,
        sync_id=op.sync_id,
        action=op.action,
        status=result["status"],
        response=result,
    ))
    try:
        db.commit()
    except IntegrityError:
        # A concurrent push of the same op_id won the race. The transaction
        # (including any business mutation) rolled back; return the winner.
        db.rollback()
        existing = db.query(SyncOperation).filter(SyncOperation.op_id == op.op_id).first()
        if existing is not None:
            return _replay_result(existing)
        raise
    return result


def push_operations(db: Session, payload: SyncPushRequest) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    for op in payload.operations:
        existing = db.query(SyncOperation).filter(SyncOperation.op_id == op.op_id).first()
        if existing is not None:
            results.append(_replay_result(existing))
            continue

        try:
            row = _apply_operation(db, op)
            server = serialize_entity(db, op.entity, row)
            result = _make_result(op, "applied", row.version, server)
        except OpConflict as exc:
            db.rollback()
            version = exc.server.get("version") if isinstance(exc.server, dict) else None
            result = _make_result(op, "conflict", version, exc.server, exc.error)
        except OpRejected as exc:
            db.rollback()
            result = _make_result(op, "rejected", error=str(exc))
        except IntegrityError as exc:
            db.rollback()
            result = _make_result(op, "rejected", error=_integrity_message(exc))
        except Exception:
            db.rollback()
            logger.exception("Sync operation %s failed", op.op_id)
            result = _make_result(op, "rejected", error="Internal server error")

        results.append(_record_result(db, payload, op, result))
    return {"results": results}



