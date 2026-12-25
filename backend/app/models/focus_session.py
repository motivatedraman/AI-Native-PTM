from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, Index, text
from sqlalchemy.orm import relationship
from backend.app.database import Base
from backend.app.models.sync import SyncableMixin
from backend.app.services.npt import utcnow


class FocusSession(SyncableMixin, Base):
    __tablename__ = "focus_sessions"
    __table_args__ = (
        Index(
            "uq_focus_sessions_single_active",
            "status",
            unique=True,
            sqlite_where=text("status = 'active' AND deleted_at IS NULL"),
            postgresql_where=text("status = 'active' AND deleted_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    planned_minutes = Column(Integer, nullable=False)
    actual_minutes = Column(Integer, nullable=True)  # filled when the session ends
    status = Column(String(20), default="active", index=True)  # active, completed, abandoned
    break_taken = Column(Boolean, default=False, nullable=False)
    started_at = Column(DateTime(timezone=True), default=utcnow, index=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    task = relationship("Task")
