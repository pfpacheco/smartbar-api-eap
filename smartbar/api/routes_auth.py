"""Session JWT issuing endpoints for guest QR sessions and staff console."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, status

from smartbar.api.deps import ContainerDep, DBSessionDep
from smartbar.models import Session, Tab, TabStatus
from smartbar.schemas.api import (
    GuestSessionCreateRequest,
    GuestSessionResponse,
    StaffTokenRequest,
    StaffTokenResponse,
)
from smartbar.security import Role, create_access_token

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post(
    "/guest-session",
    response_model=GuestSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_guest_session(
    req: GuestSessionCreateRequest,
    db: DBSessionDep,
    container: ContainerDep,
) -> GuestSessionResponse:
    tab = Tab(table_id=req.table_id, status=TabStatus.OPEN, guest_verified_age=False)
    db.add(tab)
    db.flush()

    expires_at = datetime.now(UTC) + timedelta(seconds=container.settings.guest_session_ttl_seconds)
    session = Session(
        tab_id=tab.tab_id,
        channel=req.channel,
        language=req.language,
        expires_at=expires_at,
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    token = create_access_token(
        container.settings,
        subject=str(session.session_id),
        role=Role.GUEST,
        table_id=req.table_id,
        session_id=str(session.session_id),
        tab_id=str(tab.tab_id),
    )
    return GuestSessionResponse(
        access_token=token,
        session_id=session.session_id,
        tab_id=tab.tab_id,
        table_id=req.table_id,
    )


@router.post("/staff-token", response_model=StaffTokenResponse)
def create_staff_token(
    req: StaffTokenRequest,
    container: ContainerDep,
) -> StaffTokenResponse:
    if req.role == Role.GUEST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Use /guest-session to issue guest tokens",
        )
    token = create_access_token(
        container.settings,
        subject=req.staff_id,
        role=req.role,
    )
    return StaffTokenResponse(access_token=token, role=req.role)
