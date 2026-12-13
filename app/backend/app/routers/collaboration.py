"""Editing ownership endpoints; viewing never allocates a resource."""
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import collaboration as service, events
from ..db import SessionLocal, get_db
from ..security import authenticated_user, bearer, current_user
from ..mutations import ShopCommand, apply_shop_command
from .mapstate import bump

router = APIRouter(prefix="/api/spaces", tags=["collaboration"])
stream_router = APIRouter(prefix="/api/collaboration", tags=["collaboration"])


@stream_router.get('/snapshot')
def snapshot(layer: str = 'tc', floor: str | None = None,
             user=Depends(current_user), db: Session = Depends(get_db)):
    return events.snapshot(db, user, layer, floor)


@stream_router.get('/events')
def stream(request: Request, after: int = Query(0, ge=0), creds=Depends(bearer)):
    # Do not use a request-scoped yield dependency: it would hold a connection
    # for the lifetime of this stream. Each poll authenticates in a short session.
    with SessionLocal() as db:
        authenticated_user(request, creds, db)
    return StreamingResponse(events.stream_events(request, creds, after), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'})


class AcquireLease(BaseModel):
    edit_session_id: str = Field(min_length=1, max_length=64)


class LeaseProof(AcquireLease):
    token: str = Field(min_length=1, max_length=128)
    generation: int = Field(ge=1)


@router.post("/{space_uid}/commands")
def save_command(space_uid: str, body: ShopCommand, request: Request,
                 user=Depends(current_user), db: Session = Depends(get_db)):
    result = apply_shop_command(db, user, space_uid, body, request)
    db.commit()
    bump()
    return result


@router.get("/{space_uid}/lease")
def status(space_uid: str, user=Depends(current_user), db: Session = Depends(get_db)):
    return service.lease_status(db, user, space_uid)


@router.post("/{space_uid}/lease/acquire")
def acquire(space_uid: str, body: AcquireLease, user=Depends(current_user), db: Session = Depends(get_db)):
    result = service.acquire_lease(db, user, space_uid, body.edit_session_id)
    db.commit()
    return result


@router.post("/{space_uid}/lease/renew")
def renew(space_uid: str, body: LeaseProof, user=Depends(current_user), db: Session = Depends(get_db)):
    result = service.renew_lease(db, user, space_uid, body.model_dump())
    db.commit()
    return result


@router.post("/{space_uid}/lease/release")
def release(space_uid: str, body: LeaseProof, user=Depends(current_user), db: Session = Depends(get_db)):
    result = service.release_lease(db, user, space_uid, body.model_dump())
    db.commit()
    return result
