from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.schemas.sync import SyncPushRequest, SyncPushResponse, SyncSnapshotResponse
from backend.app.services.sync_service import build_snapshot, push_operations

router = APIRouter(prefix="/api/sync", tags=["Sync"])


@router.get("/snapshot", response_model=SyncSnapshotResponse)
def get_sync_snapshot(db: Session = Depends(get_db)):
    return build_snapshot(db)


@router.post("/push", response_model=SyncPushResponse)
def push_sync_operations(payload: SyncPushRequest, db: Session = Depends(get_db)):
    return push_operations(db, payload)
