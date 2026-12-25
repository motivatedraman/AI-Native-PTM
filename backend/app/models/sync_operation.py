"""Idempotency ledger for push operations.

Each client operation id is stored once with the result that was returned.
Replaying an operation (after a timeout, reconnect, or app restart) returns
that stored result instead of applying the mutation a second time.
"""
from sqlalchemy import Column, DateTime, Integer, JSON, String
from backend.app.database import Base
from backend.app.services.npt import utcnow


class SyncOperation(Base):
    __tablename__ = "sync_operations"

    id = Column(Integer, primary_key=True)
    op_id = Column(String(128), nullable=False, unique=True, index=True)
    device_id = Column(String(128), nullable=True)
    entity = Column(String(32), nullable=False)
    sync_id = Column(String(36), nullable=False)
    action = Column(String(16), nullable=False)
    status = Column(String(32), nullable=False)
    response = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
