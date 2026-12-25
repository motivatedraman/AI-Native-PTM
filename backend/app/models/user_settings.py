from sqlalchemy import Column, Integer, DateTime, String, JSON, Index, text
from backend.app.database import Base
from backend.app.models.sync import SyncableMixin
from backend.app.services.npt import utcnow


class UserSettings(SyncableMixin, Base):
    __tablename__ = "user_settings"
    __table_args__ = (
        Index(
            "uq_user_settings_user_key_active",
            "user_key",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_key = Column(String(50), nullable=False, default="default")
    available_start_hour = Column(Integer, default=6)
    available_end_hour = Column(Integer, default=22)
    daily_chunks = Column(JSON, nullable=True)
    timezone = Column(String(50), default="Asia/Kathmandu")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
