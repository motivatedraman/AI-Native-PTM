import csv
import io
from datetime import datetime, timedelta
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import desc

from backend.app.database import get_db
from backend.app.models import Task, FocusSession
from backend.app.schemas import FocusSessionCreate, FocusSessionUpdate, FocusSessionResponse
from backend.app.services import log_activity
from backend.app.services.npt import utcnow

router = APIRouter(prefix="/api/focus", tags=["Focus"])


@router.post("/sessions", response_model=FocusSessionResponse, status_code=status.HTTP_201_CREATED)
def start_focus_session(payload: FocusSessionCreate, db: Session = Depends(get_db)):
    """Start a new focus timer session, optionally bound to a task."""
    task = None
    if payload.task_id is not None:
        task = db.query(Task).filter(Task.id == payload.task_id).first()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

    session = FocusSession(
        task_id=payload.task_id,
        planned_minutes=payload.planned_minutes,
        status="active",
        started_at=utcnow()
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    if task:
        # Nudge the task into the doing state when a focus session begins on it
        if task.status not in ("done", "doing"):
            task.status = "doing"
            task.updated_at = utcnow()
            db.commit()
            db.refresh(session)

        log_activity(
            db, action_type="focus_started",
            description=f"Started a {payload.planned_minutes}m focus session on '{task.title}'",
            task_id=task.id,
            details={"focus_session_id": session.id, "planned_minutes": payload.planned_minutes}
        )
    else:
        log_activity(
            db, action_type="focus_started",
            description=f"Started a {payload.planned_minutes}m focus session",
            details={"focus_session_id": session.id, "planned_minutes": payload.planned_minutes}
        )

    return session


@router.patch("/sessions/{session_id}", response_model=FocusSessionResponse)
def end_focus_session(session_id: int, payload: FocusSessionUpdate, db: Session = Depends(get_db)):
    """End a focus session: records actual minutes and logs them against the task."""
    session = db.query(FocusSession).filter(FocusSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Focus session not found")
    if session.status != "active":
        raise HTTPException(status_code=400, detail="Focus session already ended")

    data = payload.model_dump(exclude_unset=True)

    actual_minutes = data.get("actual_minutes")
    final_status = data.get("status") or "completed"

    session.actual_minutes = actual_minutes if actual_minutes is not None else 0
    session.status = final_status
    session.break_taken = bool(data.get("break_taken", False))
    session.ended_at = utcnow()

    logged_task: Optional[Task] = None
    if session.task_id:
        task = db.query(Task).filter(Task.id == session.task_id).first()
        if task:
            logged_task = task
            if session.actual_minutes > 0:
                task.spent_minutes = (task.spent_minutes or 0) + session.actual_minutes
                task.updated_at = utcnow()

    db.commit()

    if logged_task:
        log_activity(
            db, action_type="focus_completed",
            description=f"Focus session ended: {session.actual_minutes}m logged to '{logged_task.title}' ({final_status})",
            task_id=logged_task.id,
            details={
                "focus_session_id": session.id,
                "planned_minutes": session.planned_minutes,
                "actual_minutes": session.actual_minutes,
                "final_status": final_status,
                "break_taken": session.break_taken
            }
        )

    db.refresh(session)
    return session


@router.get("/sessions", response_model=List[FocusSessionResponse])
def list_focus_sessions(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db)
):
    """Recent focus sessions, newest first."""
    # FocusSessionResponse embeds a full TaskResponse, so the task's own
    # relationships must be eager-loaded or each session lazy-loads them.
    sessions = (
        db.query(FocusSession)
        .options(
            selectinload(FocusSession.task).selectinload(Task.subtasks),
            selectinload(FocusSession.task).selectinload(Task.tags),
            selectinload(FocusSession.task).selectinload(Task.project),
        )
        .order_by(desc(FocusSession.started_at))
        .limit(limit)
        .all()
    )
    return sessions


@router.get("/export")
def export_focus_sessions(
    days: int = Query(7, ge=1, le=365),
    db: Session = Depends(get_db)
):
    """Export recent focus sessions as CSV for lightweight time-tracking reports."""
    cutoff = utcnow() - timedelta(days=days)
    sessions = (
        db.query(FocusSession)
        .options(selectinload(FocusSession.task))
        .filter(FocusSession.started_at >= cutoff)
        .order_by(desc(FocusSession.started_at))
        .all()
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["started_at", "ended_at", "task_title", "planned_minutes", "actual_minutes", "status"])
    for s in sessions:
        writer.writerow([
            s.started_at.isoformat() if s.started_at else "",
            s.ended_at.isoformat() if s.ended_at else "",
            s.task.title if s.task else "",
            s.planned_minutes,
            s.actual_minutes if s.actual_minutes is not None else 0,
            s.status,
        ])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="nexus-worklog-{days}d.csv"'},
    )
