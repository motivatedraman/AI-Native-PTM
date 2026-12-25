from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models.user_settings import UserSettings
from backend.app.schemas import UserSettingsResponse, UserSettingsUpdateRequest
from backend.app.services.npt import utcnow

router = APIRouter(prefix="/api/settings", tags=["User Settings"])


def _get_or_create_settings(db: Session) -> UserSettings:
    settings = db.query(UserSettings).filter(
        UserSettings.user_key == "default",
        UserSettings.deleted_at.is_(None),
    ).first()
    if not settings:
        settings = UserSettings(user_key="default")
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


def _to_response(settings: UserSettings) -> UserSettingsResponse:
    return UserSettingsResponse(
        sync_id=settings.sync_id,
        version=settings.version,
        deleted_at=settings.deleted_at,
        available_start_hour=settings.available_start_hour,
        available_end_hour=settings.available_end_hour,
        daily_chunks=settings.daily_chunks,
        timezone=settings.timezone,
    )


@router.get("", response_model=UserSettingsResponse)
def get_settings(db: Session = Depends(get_db)):
    return _to_response(_get_or_create_settings(db))


@router.patch("", response_model=UserSettingsResponse)
def update_settings(payload: UserSettingsUpdateRequest, db: Session = Depends(get_db)):
    settings = _get_or_create_settings(db)
    if payload.available_start_hour is not None:
        settings.available_start_hour = payload.available_start_hour
    if payload.available_end_hour is not None:
        settings.available_end_hour = payload.available_end_hour
    if payload.daily_chunks is not None:
        settings.daily_chunks = payload.daily_chunks
    if payload.timezone is not None:
        settings.timezone = payload.timezone
    # A PATCH is a new server revision even when the submitted values match
    # what is stored, so offline clients see a version bump to reconcile.
    settings.updated_at = utcnow()
    db.commit()
    db.refresh(settings)
    return _to_response(settings)
