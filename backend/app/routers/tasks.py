from datetime import datetime, timedelta
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import or_, desc, and_

from backend.app.database import get_db
from backend.app.models import Task, Project, Tag, Subtask, FocusSession, TaskDependency
from backend.app.schemas import (
    TaskCreate, TaskUpdate, TaskResponse, TaskQuickAdd,
    SubtaskCreate, SubtaskUpdate, SubtaskResponse
)
from backend.app.services import log_activity, ai_service
from backend.app.services.npt import utcnow, as_utc

router = APIRouter(prefix="/api/tasks", tags=["Tasks"])


def _apply_task_filters(
    query,
    *,
    status: Optional[str] = None,
    category: Optional[str] = None,
    project_id: Optional[int] = None,
    priority: Optional[str] = None,
    tag: Optional[str] = None,
    search: Optional[str] = None,
):
    query = query.filter(Task.deleted_at.is_(None))
    if status:
        query = query.filter(Task.status == status)
    if category:
        query = query.filter(Task.category.ilike(category))
    if project_id is not None:
        query = query.filter(Task.project_id == project_id)
    if priority:
        query = query.filter(Task.priority == priority)
    if tag:
        query = query.filter(Task.tags.any(
            and_(Tag.name.ilike(tag), Tag.deleted_at.is_(None))
        ))
    if search:
        search_fmt = f"%{search}%"
        query = query.filter(or_(Task.title.ilike(search_fmt), Task.description.ilike(search_fmt)))
    return query


def _validate_project_exists(db: Session, project_id: Optional[int]) -> None:
    if project_id is not None and not db.query(Project.id).filter(
        Project.id == project_id, Project.deleted_at.is_(None)
    ).first():
        raise HTTPException(status_code=400, detail="Project not found")


def _validate_parent_task(
    db: Session,
    task_id: Optional[int],
    parent_task_id: Optional[int],
) -> None:
    if parent_task_id is None:
        return
    if task_id is not None and parent_task_id == task_id:
        raise HTTPException(status_code=400, detail="Task cannot be its own parent")

    parent = db.query(Task).filter(
        Task.id == parent_task_id, Task.deleted_at.is_(None)
    ).first()
    if not parent:
        raise HTTPException(status_code=400, detail="Parent task not found")
    if task_id is None:
        return

    seen = {parent_task_id}
    current = parent
    while current.parent_task_id is not None:
        if current.parent_task_id == task_id:
            raise HTTPException(status_code=400, detail="Parent task would create a cycle")
        if current.parent_task_id in seen:
            break
        seen.add(current.parent_task_id)
        current = db.query(Task).filter(
            Task.id == current.parent_task_id, Task.deleted_at.is_(None)
        ).first()
        if not current:
            break


def _validate_tags(db: Session, tag_ids: Optional[List[int]]) -> List[Tag]:
    if not tag_ids:
        return []
    unique_ids = set(tag_ids)
    tags = db.query(Tag).filter(
        Tag.id.in_(unique_ids), Tag.deleted_at.is_(None)
    ).all()
    if len(tags) != len(unique_ids):
        raise HTTPException(status_code=400, detail="One or more tags not found")
    return tags


@router.get("", response_model=List[TaskResponse])
def get_tasks(
    status: Optional[str] = Query(None, description="Filter by status: inbox, planned, doing, done"),
    category: Optional[str] = Query(None, description="Filter by category"),
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    priority: Optional[str] = Query(None, description="Filter by priority"),
    tag: Optional[str] = Query(None, description="Filter by tag name"),
    search: Optional[str] = Query(None, description="Search keyword in title/description"),
    limit: int = Query(500, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    query = _apply_task_filters(
        db.query(Task),
        status=status,
        category=category,
        project_id=project_id,
        priority=priority,
        tag=tag,
        search=search,
    )

    # Eager-load every relationship TaskResponse serializes. Without this
    # SQLAlchemy lazy-loads each one per row: measured at 201 queries /
    # 294 ms for 100 tasks, versus 3 queries / 30 ms with selectinload.
    query = query.options(
        selectinload(Task.subtasks),
        selectinload(Task.tags),
        selectinload(Task.project),
    )

    # Order: Priority/Due date hierarchy.
    #
    # `nullslast()` puts tasks with no due date at the END. Combined with a
    # hard limit that silently truncated the list: with the old default of
    # 100, anything past 100 tasks dropped off the response, and inbox
    # captures (which never have a due date) were the first to go. The task
    # still existed, still appeared in activity_logs, and simply was not in
    # the response after a refresh.
    #
    # The client pages through this with LIMIT/OFFSET, so the sort has to be
    # a *total* order: without a unique tiebreaker, rows sharing a sort key
    # can come back in a different order on each query and OFFSET then skips
    # rows outright. `id` is unique and monotonic, so descending on it makes
    # the ordering deterministic and keeps a freshly created task adjacent
    # to others from the same moment.
    #
    # Expose the true total so a client can detect truncation instead of
    # assuming it has everything.
    tasks = query.order_by(
        Task.due_date.asc().nullslast(),
        desc(Task.created_at),
        desc(Task.id),
    ).offset(offset).limit(limit).all()
    return tasks


@router.get("/count")
def count_tasks(
    status: Optional[str] = Query(None, description="Filter by status: inbox, planned, doing, done"),
    category: Optional[str] = Query(None, description="Filter by category"),
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    priority: Optional[str] = Query(None, description="Filter by priority"),
    tag: Optional[str] = Query(None, description="Filter by tag name"),
    search: Optional[str] = Query(None, description="Search keyword in title/description"),
    db: Session = Depends(get_db),
):
    """Total matching the same filters as GET /api/tasks, ignoring limit."""
    query = _apply_task_filters(
        db.query(Task),
        status=status,
        category=category,
        project_id=project_id,
        priority=priority,
        tag=tag,
        search=search,
    )
    return {"total": query.count()}

@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(task_in: TaskCreate, db: Session = Depends(get_db)):
    _validate_project_exists(db, task_in.project_id)
    _validate_parent_task(db, None, task_in.parent_task_id)

    task = Task(
        title=task_in.title,
        description=task_in.description,
        status=task_in.status or "inbox",
        priority=task_in.priority or "medium",
        due_date=as_utc(task_in.due_date) if task_in.due_date else None,
        estimated_minutes=task_in.estimated_minutes,
        category=task_in.category or "Personal",
        project_id=task_in.project_id,
        parent_task_id=task_in.parent_task_id,
        ai_metadata=task_in.ai_metadata,
        created_at=utcnow()
    )

    # Attach tags if any
    if task_in.tag_ids:
        tags = _validate_tags(db, task_in.tag_ids)
        task.tags.extend(tags)

    db.add(task)
    db.flush()

    # Add initial subtasks if any
    if task_in.initial_subtasks:
        for idx, sub_title in enumerate(task_in.initial_subtasks, start=1):
            sub = Subtask(task_id=task.id, title=sub_title, order=idx)
            db.add(sub)

    db.commit()
    db.refresh(task)

    # Log activity
    log_activity(db, action_type="task_created", description=f"Created task '{task.title}'", task_id=task.id)

    return task

@router.post("/quick-add", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def quick_add_task(payload: TaskQuickAdd, db: Session = Depends(get_db)):
    """Fast-capture natural language entry."""
    raw_text = payload.raw_text.strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Text cannot be empty")

    parsed = await ai_service.parse_task(raw_text)

    # Resolve project if suggested
    project_id = None
    if parsed.suggested_project:
        project = db.query(Project).filter(
            Project.name.ilike(parsed.suggested_project),
            Project.deleted_at.is_(None),
        ).first()
        if project:
            project_id = project.id

    due_dt = None
    if parsed.due_date_iso:
        try:
            due_dt = datetime.fromisoformat(parsed.due_date_iso)
        except Exception:
            pass
        # Normalize to aware UTC. A naive value would be read as server-local
        # time when Postgres casts it into timestamptz, and this server runs
        # in UTC while the user is in Nepal -- so the naive case is the one
        # that silently lands 05:45 out. ai_service already emits offset-aware
        # values; this covers anything that slips through without one.
        if due_dt is not None:
            due_dt = as_utc(due_dt)

    task = Task(
        title=parsed.title,
        status="inbox",
        priority=parsed.priority or "medium",
        due_date=due_dt,
        estimated_minutes=parsed.estimated_minutes,
        category=parsed.category or "Personal",
        project_id=project_id,
        created_at=utcnow(),
        ai_metadata={
            "raw_input": raw_text,
            "confidence": parsed.confidence,
            "reasoning": parsed.reasoning,
            "suggested_tags": parsed.suggested_tags
        }
    )

    db.add(task)
    db.flush()

    # Link tags matching suggested_tags
    if parsed.suggested_tags:
        for t_name in parsed.suggested_tags:
            tag = db.query(Tag).filter(
                Tag.name.ilike(t_name), Tag.deleted_at.is_(None)
            ).first()
            if not tag:
                tag = Tag(name=t_name)
                db.add(tag)
                db.flush()
            task.tags.append(tag)

    db.commit()
    db.refresh(task)

    log_activity(db, action_type="task_created", description=f"Quick-captured task '{task.title}'", task_id=task.id)
    return task

@router.get("/{task_id}", response_model=TaskResponse)
def get_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(
        Task.id == task_id, Task.deleted_at.is_(None)
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task

@router.patch("/{task_id}", response_model=TaskResponse)
def update_task(task_id: int, task_update: TaskUpdate, db: Session = Depends(get_db)):
    task = db.query(Task).filter(
        Task.id == task_id, Task.deleted_at.is_(None)
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    old_status = task.status
    update_data = task_update.model_dump(exclude_unset=True)

    if "project_id" in update_data:
        _validate_project_exists(db, update_data["project_id"])
    if "parent_task_id" in update_data:
        _validate_parent_task(db, task_id, update_data["parent_task_id"])

    # Handle tag_ids specially
    if "tag_ids" in update_data:
        tag_ids = update_data.pop("tag_ids")
        if tag_ids is not None:
            task.tags = _validate_tags(db, tag_ids)

    # Apply updates
    for field, value in update_data.items():
        setattr(task, field, value)

    # Same normalization as create: an aware due_date must not be cast into
    # timestamptz using the server's timezone.
    if update_data.get("due_date") is not None:
        task.due_date = as_utc(task.due_date)

    # If status changed
    task.updated_at = utcnow()
    if task.status != old_status:
        if task.status == "done":
            task.completed_at = utcnow()
            log_activity(
                db, action_type="task_completed",
                description=f"Completed task '{task.title}'",
                task_id=task.id,
                details={"from_status": old_status, "to_status": task.status}
            )
        else:
            task.completed_at = None
            log_activity(
                db, action_type="task_moved",
                description=f"Moved '{task.title}' from {old_status.upper()} to {task.status.upper()}",
                task_id=task.id,
                details={"from_status": old_status, "to_status": task.status}
            )
    else:
        log_activity(db, action_type="task_edited", description=f"Updated details for '{task.title}'", task_id=task.id)

    db.commit()
    db.refresh(task)
    return task

def _next_due_date(base_dt: Optional[datetime], rule: str) -> datetime:
    """Compute the next due date for a minimal recurrence rule."""
    anchor = as_utc(base_dt) if base_dt else utcnow()
    if rule == "daily":
        return anchor + timedelta(days=1)
    if rule == "weekdays":
        nxt = anchor + timedelta(days=1)
        while nxt.weekday() >= 5:  # Sat=5, Sun=6
            nxt += timedelta(days=1)
        return nxt
    if rule == "weekly":
        return anchor + timedelta(days=7)
    if rule == "monthly":
        month = anchor.month + 1
        year = anchor.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        # Clamp day to end of target month (e.g. Jan 31 -> Feb 28/29)
        if month == 12:
            last_day = 31
        else:
            last_day = (datetime(year, month + 1, 1) - timedelta(days=1)).day
        return anchor.replace(year=year, month=month, day=min(anchor.day, last_day))
    return anchor + timedelta(days=1)


@router.post("/{task_id}/complete", response_model=TaskResponse)
def complete_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(
        Task.id == task_id, Task.deleted_at.is_(None)
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    old_status = task.status
    task.status = "done"
    task.completed_at = utcnow()
    task.updated_at = utcnow()

    spawned_task = None
    recurrence = (task.ai_metadata or {}).get("recurrence") if isinstance(task.ai_metadata, dict) else None
    if old_status != "done" and recurrence in ("daily", "weekdays", "weekly", "monthly"):
        spawned_task = Task(
            title=task.title,
            description=task.description,
            status="planned",
            priority=task.priority,
            due_date=_next_due_date(task.due_date, recurrence),
            estimated_minutes=task.estimated_minutes,
            spent_minutes=0,
            category=task.category,
            project_id=task.project_id,
            ai_metadata={"recurrence": recurrence},
        )
        if task.tags:
            spawned_task.tags = list(task.tags)
        db.add(spawned_task)

    db.commit()
    db.refresh(task)

    log_activity(
        db, action_type="task_completed",
        description=f"Completed task '{task.title}'",
        task_id=task.id,
        details={"from_status": old_status, "to_status": "done"}
    )
    if spawned_task is not None:
        db.refresh(spawned_task)
        log_activity(
            db, action_type="task_created",
            description=f"Scheduled next {recurrence} occurrence of '{spawned_task.title}'",
            task_id=spawned_task.id,
            details={"recurrence": recurrence, "from_task_id": task.id}
        )
    return task

@router.post("/{task_id}/reopen", response_model=TaskResponse)
def reopen_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(
        Task.id == task_id, Task.deleted_at.is_(None)
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    task.status = "planned"
    task.completed_at = None
    task.updated_at = utcnow()
    db.commit()
    db.refresh(task)

    log_activity(db, action_type="task_reopened", description=f"Reopened task '{task.title}'", task_id=task.id)
    return task

@router.post("/{task_id}/log-time", response_model=TaskResponse)
def log_task_time(task_id: int, minutes: int = Query(..., ge=1, le=1440), db: Session = Depends(get_db)):
    task = db.query(Task).filter(
        Task.id == task_id, Task.deleted_at.is_(None)
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    task.spent_minutes = (task.spent_minutes or 0) + minutes
    task.updated_at = utcnow()

    log_activity(
        db, action_type="time_logged",
        description=f"Worked {minutes}m on '{task.title}' ({task.spent_minutes}/{task.estimated_minutes or '?'}m)",
        task_id=task.id,
        details={"minutes_logged": minutes, "total_spent": task.spent_minutes}
    )

    db.commit()
    db.refresh(task)
    return task

@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(
        Task.id == task_id, Task.deleted_at.is_(None)
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    title = task.title
    now = utcnow()

    # Tombstone children and relations instead of physically deleting them.
    for subtask in db.query(Subtask).filter(
        Subtask.task_id == task.id, Subtask.deleted_at.is_(None)
    ).all():
        subtask.soft_delete(now)

    for dep in db.query(TaskDependency).filter(
        TaskDependency.deleted_at.is_(None),
        or_(TaskDependency.task_id == task.id, TaskDependency.depends_on_id == task.id),
    ).all():
        dep.soft_delete(now)

    # Match the old DB cascade: child tasks are unlinked, focus sessions keep
    # their record but lose the deleted task reference, and tag joins go away.
    for child in db.query(Task).filter(
        Task.parent_task_id == task.id, Task.deleted_at.is_(None)
    ).all():
        child.parent_task_id = None
    for session in db.query(FocusSession).filter(
        FocusSession.task_id == task.id, FocusSession.deleted_at.is_(None)
    ).all():
        session.task_id = None
    task.tags.clear()

    task.soft_delete(now)
    db.commit()

    log_activity(db, action_type="task_deleted", description=f"Deleted task '{title}'")
    return None

# Subtask Endpoints
@router.post("/{task_id}/subtasks", response_model=SubtaskResponse, status_code=status.HTTP_201_CREATED)
def add_subtask(task_id: int, sub_in: SubtaskCreate, db: Session = Depends(get_db)):
    task = db.query(Task).filter(
        Task.id == task_id, Task.deleted_at.is_(None)
    ).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    subtask = Subtask(
        task_id=task.id,
        title=sub_in.title,
        is_completed=sub_in.is_completed or False,
        order=sub_in.order or (len(task.subtasks) + 1)
    )
    db.add(subtask)
    db.commit()
    db.refresh(subtask)
    return subtask

@router.patch("/{task_id}/subtasks/{subtask_id}", response_model=SubtaskResponse)
def update_subtask(task_id: int, subtask_id: int, sub_up: SubtaskUpdate, db: Session = Depends(get_db)):
    subtask = db.query(Subtask).filter(
        Subtask.id == subtask_id,
        Subtask.task_id == task_id,
        Subtask.deleted_at.is_(None),
    ).first()
    if not subtask:
        raise HTTPException(status_code=404, detail="Subtask not found")

    data = sub_up.model_dump(exclude_unset=True)
    for field, val in data.items():
        setattr(subtask, field, val)

    db.commit()
    db.refresh(subtask)
    return subtask

@router.delete("/{task_id}/subtasks/{subtask_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subtask(task_id: int, subtask_id: int, db: Session = Depends(get_db)):
    subtask = db.query(Subtask).filter(
        Subtask.id == subtask_id,
        Subtask.task_id == task_id,
        Subtask.deleted_at.is_(None),
    ).first()
    if not subtask:
        raise HTTPException(status_code=404, detail="Subtask not found")

    subtask.soft_delete()
    db.commit()
    return None
