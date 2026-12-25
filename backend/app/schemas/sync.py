"""Offline-sync API schemas.

Snapshot rows use ``sync_id`` for every identity and foreign key so a client
can rebuild the workspace locally without depending on server integer ids.
Push operations address entities by ``sync_id`` and carry the last server
version the client saw for optimistic concurrency.
"""
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


SyncEntity = Literal[
    "project",
    "tag",
    "task",
    "subtask",
    "task_dependency",
    "focus_session",
    "user_settings",
]
SyncAction = Literal["upsert", "delete"]
SyncStatus = Literal["inbox", "planned", "doing", "done"]
SyncPriority = Literal["low", "medium", "high", "urgent"]


def normalize_uuid(value: str) -> str:
    return str(uuid.UUID(value.strip()))


class SyncOperationRequest(BaseModel):
    op_id: str = Field(..., min_length=1, max_length=128)
    entity: SyncEntity
    action: SyncAction
    sync_id: str = Field(..., min_length=1, max_length=36)
    base_version: int = Field(0, ge=0)
    data: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("op_id")
    @classmethod
    def validate_op_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("op_id cannot be empty")
        return cleaned

    @field_validator("sync_id")
    @classmethod
    def validate_sync_id(cls, value: str) -> str:
        return normalize_uuid(value)


class SyncPushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: Optional[str] = Field(None, max_length=128)
    operations: List[SyncOperationRequest] = Field(default_factory=list, max_length=500)


class SyncOperationResult(BaseModel):
    op_id: str
    entity: SyncEntity
    sync_id: str
    action: SyncAction
    status: Literal["applied", "conflict", "rejected"]
    version: Optional[int] = None
    server: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    replayed: bool = False


class SyncPushResponse(BaseModel):
    results: List[SyncOperationResult] = Field(default_factory=list)


# ─── Snapshot rows ───────────────────────────────────────────

class SyncProjectRow(BaseModel):
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    name: str
    description: Optional[str] = None
    color: Optional[str] = None
    category: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class SyncTagRow(BaseModel):
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    name: str
    color: Optional[str] = None
    created_at: datetime


class SyncTaskRow(BaseModel):
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    title: str
    description: Optional[str] = None
    status: str
    priority: str
    due_date: Optional[datetime] = None
    estimated_minutes: Optional[int] = None
    spent_minutes: int
    category: Optional[str] = None
    project_sync_id: Optional[str] = None
    parent_task_sync_id: Optional[str] = None
    tag_sync_ids: List[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None
    ai_metadata: Optional[Dict[str, Any]] = None


class SyncSubtaskRow(BaseModel):
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    task_sync_id: str
    title: str
    is_completed: bool
    order: int
    created_at: datetime


class SyncTaskDependencyRow(BaseModel):
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    task_sync_id: str
    depends_on_sync_id: str
    created_at: datetime


class SyncFocusSessionRow(BaseModel):
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    task_sync_id: Optional[str] = None
    planned_minutes: int
    actual_minutes: Optional[int] = None
    status: str
    break_taken: bool
    started_at: datetime
    ended_at: Optional[datetime] = None


class SyncUserSettingsRow(BaseModel):
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    available_start_hour: int
    available_end_hour: int
    daily_chunks: Optional[List[Dict[str, str]]] = None
    timezone: str
    created_at: datetime
    updated_at: datetime


class SyncSnapshotResponse(BaseModel):
    schema_version: int = 1
    server_time: datetime
    projects: List[SyncProjectRow] = Field(default_factory=list)
    tags: List[SyncTagRow] = Field(default_factory=list)
    tasks: List[SyncTaskRow] = Field(default_factory=list)
    subtasks: List[SyncSubtaskRow] = Field(default_factory=list)
    task_dependencies: List[SyncTaskDependencyRow] = Field(default_factory=list)
    focus_sessions: List[SyncFocusSessionRow] = Field(default_factory=list)
    user_settings: List[SyncUserSettingsRow] = Field(default_factory=list)


# ─── Push data payloads ──────────────────────────────────────

class ProjectSyncData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, max_length=100)
    description: Optional[str] = Field(None, max_length=500)
    color: Optional[str] = Field(None, max_length=20)
    category: Optional[str] = Field(None, max_length=50)


class TagSyncData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, max_length=50)
    color: Optional[str] = Field(None, max_length=20)


class TaskSyncData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = None
    status: Optional[SyncStatus] = None
    priority: Optional[SyncPriority] = None
    due_date: Optional[datetime] = None
    estimated_minutes: Optional[int] = Field(None, ge=1, le=100000)
    spent_minutes: Optional[int] = Field(None, ge=0, le=100000)
    category: Optional[str] = Field(None, max_length=50)
    project_sync_id: Optional[str] = Field(None, max_length=36)
    parent_task_sync_id: Optional[str] = Field(None, max_length=36)
    tag_sync_ids: Optional[List[str]] = Field(None, max_length=200)
    ai_metadata: Optional[Dict[str, Any]] = None
    completed_at: Optional[datetime] = None


class SubtaskSyncData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_sync_id: Optional[str] = Field(None, max_length=36)
    title: Optional[str] = Field(None, max_length=255)
    is_completed: Optional[bool] = None
    order: Optional[int] = Field(None, ge=0, le=100000)


class TaskDependencySyncData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_sync_id: Optional[str] = Field(None, max_length=36)
    depends_on_sync_id: Optional[str] = Field(None, max_length=36)


class FocusSessionSyncData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_sync_id: Optional[str] = Field(None, max_length=36)
    planned_minutes: Optional[int] = Field(None, ge=1, le=600)
    actual_minutes: Optional[int] = Field(None, ge=0, le=1440)
    status: Optional[Literal["active", "completed", "abandoned"]] = None
    break_taken: Optional[bool] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None


class UserSettingsSyncData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available_start_hour: Optional[int] = Field(None, ge=0, le=24)
    available_end_hour: Optional[int] = Field(None, ge=0, le=24)
    daily_chunks: Optional[List[Dict[str, str]]] = None
    timezone: Optional[str] = Field(None, max_length=50)
