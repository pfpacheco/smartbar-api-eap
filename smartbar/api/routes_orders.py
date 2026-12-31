"""Order validation, idempotent tab update, submission, and escalation routes."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from smartbar.api.deps import (
    ContainerDep,
    DBSessionDep,
    EscalationActorDep,
    GuestOrAnyDep,
    IdempotencyKeyDep,
)
from smartbar.schemas.api import (
    EscalationDTO,
    SubmitOrderResponse,
    UpdateTabResponse,
    ValidateOrderResponse,
)
from smartbar.schemas.tools import (
    EscalateRequest,
    SubmitOrderRequest,
    UpdateTabRequest,
    ValidateOrderRequest,
)

router = APIRouter(prefix="/api/v1", tags=["orders"])


@router.post("/orders/validate", response_model=ValidateOrderResponse)
async def validate_order(
    req: ValidateOrderRequest,
    principal: GuestOrAnyDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> ValidateOrderResponse:
    try:
        return await container.orders.validate_order(
            db,
            req,
            tab_id=UUID(principal.tab_id) if principal.tab_id else None,
            session_id=UUID(principal.session_id) if principal.session_id else None,
            actor_role=principal.role.value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.patch("/tabs/{tab_id}", response_model=UpdateTabResponse)
def update_tab(
    tab_id: UUID,
    req: UpdateTabRequest,
    idempotency_key: IdempotencyKeyDep,
    _principal: GuestOrAnyDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> UpdateTabResponse:
    try:
        return container.orders.update_tab(
            db,
            tab_id=tab_id,
            req=req,
            idempotency_key=idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/orders/submit", response_model=SubmitOrderResponse)
async def submit_to_bar(
    req: SubmitOrderRequest,
    idempotency_key: IdempotencyKeyDep,
    principal: GuestOrAnyDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> SubmitOrderResponse:
    rate_id = principal.table_id or str(req.tab_id)
    if not container.cache.allow_rate_limit(
        "order_submit",
        rate_id,
        container.settings.order_submit_rate_limit_per_min,
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Order submission rate limit exceeded",
        )
    try:
        return await container.orders.submit_to_bar(
            db,
            req=req,
            idempotency_key=idempotency_key,
            session_id=UUID(principal.session_id) if principal.session_id else None,
            actor_role=principal.role.value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/escalations", response_model=EscalationDTO, status_code=status.HTTP_201_CREATED)
async def escalate_to_staff(
    req: EscalateRequest,
    principal: EscalationActorDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> EscalationDTO:
    try:
        return await container.orders.create_escalation(
            db,
            req,
            actor_role=principal.role.value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
