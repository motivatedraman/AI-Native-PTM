from datetime import datetime
from typing import Optional, List, Any, Dict, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from backend.app.schemas.project import ProjectResponse
from backend.app.schemas.tag import TagResponse
from backend.app.schemas.subtask import SubtaskResponse

TaskStatus = Literal["inbox", "planned", "doing", "done"]
TaskPriority = Literal["low", "medium", "high", "urgent"]


def _clean_title(value: Optional[str]) -> str:
    if value is None:
        raise ValueError("Title cannot be null")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Title cannot be empty")
    return cleaned


class TaskBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    status: Optional[TaskStatus] = "inbox"  # inbox, planned, doing, done
    priority: Optional[TaskPriority] = "medium"  # low, medium, high, urgent
    due_date: Optional[datetime] = None
    estimated_minutes: Optional[int] = Field(None, ge=1, le=100000)
    spent_minutes: Optional[int] = Field(0, ge=0, le=100000)
    category: Optional[str] = Field("Personal", max_length=50)  # Personal, University, Work, Project, Other
    project_id: Optional[int] = None
    parent_task_id: Optional[int] = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: str) -> str:
        return _clean_title(v)

class TaskCreate(TaskBase):
    tag_ids: Optional[List[int]] = Field(default_factory=list)
    initial_subtasks: Optional[List[str]] = Field(default_factory=list)
    ai_metadata: Optional[Dict[str, Any]] = None

class TaskQuickAdd(BaseModel):
    raw_text: str
    auto_enrich: Optional[bool] = True

class TaskUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    # Normalized to aware UTC by the router. Columns are timestamptz, so a
    # naive value here would be cast using the server's timezone instead of
    # the intended one.
    due_date: Optional[datetime] = None
    estimated_minutes: Optional[int] = Field(None, ge=1, le=100000)
    spent_minutes: Optional[int] = Field(None, ge=0, le=100000)
    category: Optional[str] = Field(None, max_length=50)
    project_id: Optional[int] = None
    parent_task_id: Optional[int] = None
    ai_metadata: Optional[Dict[str, Any]] = None
    tag_ids: Optional[List[int]] = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: Optional[str]) -> Optional[str]:
        return _clean_title(v)

    @field_validator("status", "priority", "category")
    @classmethod
    def reject_null_for_required_fields(cls, v):
        if v is None:
            raise ValueError("Field cannot be null")
        return v

class TaskResponse(TaskBase):
    id: int
    sync_id: str
    version: int
    deleted_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None
    ai_metadata: Optional[Dict[str, Any]] = None
    project: Optional[ProjectResponse] = None
    tags: List[TagResponse] = Field(default_factory=list)
    subtasks: List[SubtaskResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)
