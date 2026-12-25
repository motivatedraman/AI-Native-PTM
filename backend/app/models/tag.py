from sqlalchemy import Column, Integer, String, DateTime, Table, ForeignKey, Index, text
from sqlalchemy.orm import relationship
from backend.app.database import Base
from backend.app.models.sync import SyncableMixin
from backend.app.services.npt import utcnow

task_tags = Table(
    "task_tags",
    Base.metadata,
    Column("task_id", Integer, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
)


class Tag(SyncableMixin, Base):
    __tablename__ = "tags"
    __table_args__ = (
        Index(
            "uq_tags_name_active",
            "name",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), nullable=False)
    color = Column(String(20), default="#64748b")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    tasks = relationship(
        "Task",
        secondary=task_tags,
        primaryjoin="Tag.id == task_tags.c.tag_id",
        secondaryjoin="and_(Task.id == task_tags.c.task_id, Task.deleted_at.is_(None))",
        back_populates="tags",
    )
