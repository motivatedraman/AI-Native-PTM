"""Shared columns for records that participate in device sync."""
import uuid

from sqlalchemy import Column, DateTime, Integer, String, event, inspect, text

from backend.app.services.npt import utcnow


def new_sync_id() -> str:
    return str(uuid.uuid4())


class SyncableMixin:
    sync_id = Column(
        String(36),
        nullable=False,
        unique=True,
        index=True,
        default=new_sync_id,
    )
    version = Column(Integer, nullable=False, default=1, server_default=text("1"))
    deleted_at = Column(DateTime(timezone=True), nullable=True, index=True)

    def soft_delete(self, when=None) -> None:
        """Mark this row as a tombstone instead of removing it."""
        if self.deleted_at is None:
            self.deleted_at = when or utcnow()


@event.listens_for(SyncableMixin, "before_update", propagate=True)
def _bump_sync_version(mapper, connection, target) -> None:
    # Every ORM column update is a new server revision. Core bulk updates
    # must bump version themselves; the only one is the atomic focus-session
    # end. Relationship-only dirty state (e.g. a backref collection on Tag
    # when a Task links a tag) is not a change to this row's synced data.
    state = inspect(target)
    if not any(
        state.attrs[key].history.has_changes()
        for key in state.mapper.column_attrs.keys()
        if key != "version"
    ):
        return
    target.version = (target.version or 1) + 1
