"""FR-005 KDS & Staff Escalation Console endpoints and WebSocket feed."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select

from smartbar.api.deps import AppContainer, ContainerDep, DBSessionDep, StaffDep
from smartbar.models import EscalationTicket, Session, Tab
from smartbar.schemas.api import (
    ClaimEscalationRequest,
    EscalationDTO,
    PauseAIRequest,
    PolicyOverrideRequest,
    VerifyAgeRequest,
)

router = APIRouter(tags=["kds"])


@router.get("/api/v1/kds/tickets")
def list_kds_tickets(
    _principal: StaffDep,
    container: ContainerDep,
) -> dict[str, list[dict[str, Any]]]:
    return container.kds.list_tickets_grouped()


@router.get("/api/v1/kds/escalations", response_model=list[EscalationDTO])
def list_escalations(
    _principal: StaffDep,
    db: DBSessionDep,
) -> list[EscalationDTO]:
    rows = db.scalars(select(EscalationTicket).order_by(EscalationTicket.created_at.desc())).all()
    return [EscalationDTO.model_validate(row) for row in rows]


@router.post("/api/v1/kds/escalations/{ticket_id}/claim", response_model=EscalationDTO)
def claim_escalation(
    ticket_id: UUID,
    req: ClaimEscalationRequest,
    principal: StaffDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> EscalationDTO:
    ticket = db.get(EscalationTicket, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Escalation not found")
    ticket.claimed_by = req.staff_id
    container.orders.record_audit(
        db,
        event_type="ESCALATION_CLAIMED",
        actor_role=principal.role.value,
        session_id=ticket.session_id,
        payload={"ticket_id": str(ticket_id), "claimed_by": req.staff_id},
    )
    db.commit()
    db.refresh(ticket)
    return EscalationDTO.model_validate(ticket)


@router.patch("/api/v1/kds/sessions/{session_id}/ai-pause")
def toggle_ai_pause(
    session_id: UUID,
    req: PauseAIRequest,
    principal: StaffDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> dict[str, Any]:
    session = db.get(Session, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    session.ai_paused = req.ai_paused
    container.orders.record_audit(
        db,
        event_type="STAFF_AI_PAUSE_TOGGLED",
        actor_role=principal.role.value,
        tab_id=session.tab_id,
        session_id=session.session_id,
        payload={"ai_paused": req.ai_paused},
    )
    db.commit()
    return {"session_id": str(session.session_id), "ai_paused": session.ai_paused}


@router.patch("/api/v1/kds/tabs/{tab_id}/verify-age")
def verify_guest_age(
    tab_id: UUID,
    req: VerifyAgeRequest,
    principal: StaffDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> dict[str, Any]:
    tab = db.get(Tab, tab_id)
    if tab is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tab not found")
    tab.guest_verified_age = req.guest_verified_age
    tab.updated_at = datetime.now(UTC)
    container.orders.record_audit(
        db,
        event_type="AGE_VERIFICATION_CONFIRMED",
        actor_role=principal.role.value,
        tab_id=tab.tab_id,
        payload={"guest_verified_age": req.guest_verified_age},
    )
    db.commit()
    return {"tab_id": str(tab.tab_id), "guest_verified_age": tab.guest_verified_age}


@router.post("/api/v1/kds/tabs/{tab_id}/override")
def policy_override(
    tab_id: UUID,
    req: PolicyOverrideRequest,
    principal: StaffDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> dict[str, Any]:
    tab = db.get(Tab, tab_id)
    if tab is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tab not found")
    container.orders.record_audit(
        db,
        event_type="STAFF_POLICY_OVERRIDE",
        actor_role=principal.role.value,
        tab_id=tab.tab_id,
        payload={"reason": req.reason, "staff_id": principal.sub},
    )
    db.commit()
    return {"tab_id": str(tab.tab_id), "override_recorded": True}


@router.websocket("/ws/kds")
async def kds_websocket(ws: WebSocket) -> None:
    container: AppContainer = ws.app.state.container
    await container.kds.register_ws(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        container.kds.unregister_ws(ws)
