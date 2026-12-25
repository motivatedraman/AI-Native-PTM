from sqlalchemy import Column, Integer, String, DateTime, Index, text
from sqlalchemy.orm import relationship
from backend.app.database import Base
from backend.app.models.sync import SyncableMixin
from backend.app.services.npt import utcnow


class Project(SyncableMixin, Base):
    __tablename__ = "projects"
    __table_args__ = (
        Index(
            "uq_projects_name_active",
            "name",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    description = Column(String(500), nullable=True)
    color = Column(String(20), default="#6366f1")
    category = Column(String(50), default="General")  # e.g. University, Work, Personal
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    tasks = relationship("Task", back_populates="project", cascade="all, delete-orphan")
