"""Order validation, idempotent tab mutation, submission, and escalation service."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session as SASession

from smartbar.config import Settings
from smartbar.db.redis_cache import CacheAdapter
from smartbar.logging import get_logger, redact_mapping
from smartbar.models import (
    AuditEvent,
    EscalationTicket,
    MenuItem,
    OrderLineItem,
    Session,
    Tab,
    TabStatus,
)
from smartbar.models.enums import PrepStation
from smartbar.observability import metrics, traced_span
from smartbar.schemas.api import (
    EscalationDTO,
    SubmitOrderResponse,
    TabLineDTO,
    UpdateTabResponse,
    ValidateOrderResponse,
)
from smartbar.schemas.tools import (
    EscalateRequest,
    OrderItemInput,
    SubmitOrderRequest,
    UpdateTabRequest,
    ValidateOrderRequest,
)
from smartbar.services.guardrails import GuardrailEngine
from smartbar.services.kds_service import KDSService
from smartbar.services.pos_connector import POSConnector

logger = get_logger("smartbar.orders")


class OrderService:
    """Coordinates deterministic safety gates, idempotent writes, KDS, and POS."""

    def __init__(
        self,
        settings: Settings,
        cache: CacheAdapter,
        guardrails: GuardrailEngine,
        kds: KDSService,
        pos: POSConnector,
    ) -> None:
        self.settings = settings
        self.cache = cache
        self.guardrails = guardrails
        self.kds = kds
        self.pos = pos

    @staticmethod
    def record_audit(
        db: SASession,
        *,
        event_type: str,
        actor_role: str,
        tab_id: UUID | None = None,
        session_id: UUID | None = None,
        payload: dict[str, Any] | None = None,
    ) -> AuditEvent:
        """Append a redacted safety/security audit event."""
        event = AuditEvent(
            event_type=event_type,
            actor_role=actor_role,
            tab_id=tab_id,
            session_id=session_id,
            payload_redacted=redact_mapping(payload or {}),
        )
        db.add(event)
        return event

    async def create_escalation(
        self,
        db: SASession,
        req: EscalateRequest,
        *,
        actor_role: str = "service_orchestrator",
    ) -> EscalationDTO:
        """Create escalation ticket, pause AI on session, and alert KDS."""
        session: Session | None = None
        if req.session_id is not None:
            session = db.get(Session, req.session_id)
        if session is None:
            session = db.scalars(
                select(Session)
                .join(Tab, Session.tab_id == Tab.tab_id)
                .where(Tab.table_id == req.table_id)
                .order_by(Session.created_at.desc())
            ).first()
        if session is None:
            raise ValueError(f"No active session found for table_id={req.table_id}")

        session.ai_paused = True
        session.escalation_flag = True
        session.summary = req.transcript_summary
        tab = db.get(Tab, session.tab_id)
        if tab is not None:
            tab.status = TabStatus.ESCALATED

        ticket = EscalationTicket(
            session_id=session.session_id,
            table_id=req.table_id,
            reason=req.reason,
            ai_summary=req.transcript_summary,
        )
        db.add(ticket)
        self.record_audit(
            db,
            event_type="ESCALATION_CREATED",
            actor_role=actor_role,
            tab_id=session.tab_id,
            session_id=session.session_id,
            payload={"reason": req.reason, "table_id": req.table_id},
        )
        db.commit()
        db.refresh(ticket)

        metrics.inc_counter("smartbar_escalations_total", {"reason": req.reason})
        dto = EscalationDTO.model_validate(ticket)
        await self.kds.broadcast("ESCALATION_CREATED", dto.model_dump(mode="json"))
        return dto

    async def validate_order(
        self,
        db: SASession,
        req: ValidateOrderRequest,
        *,
        tab_id: UUID | None,
        session_id: UUID | None,
        actor_role: str,
    ) -> ValidateOrderResponse:
        """Run deterministic FR-004 validation and silently escalate hard safety blocks."""
        with traced_span("tool_execution", {"tool_name": "validate_order"}):
            tab: Tab | None = db.get(Tab, tab_id) if tab_id else None
            if tab is None:
                tab = db.scalars(
                    select(Tab).where(Tab.table_id == req.table_id).order_by(Tab.created_at.desc())
                ).first()
            if tab is None:
                raise ValueError(f"No open tab found for table_id={req.table_id}")

            result = self.guardrails.evaluate_order(
                db,
                tab=tab,
                items=req.items,
                exclude_allergens=req.exclude_allergens,
                guest_message=req.guest_message,
            )
            if req.exclude_allergens:
                self.record_audit(
                    db,
                    event_type="ALLERGEN_FILTER_APPLIED",
                    actor_role=actor_role,
                    tab_id=tab.tab_id,
                    session_id=session_id,
                    payload={"excluded": [a.upper() for a in req.exclude_allergens]},
                )

            esc_id: UUID | None = None
            if not result.allowed:
                for violation in result.violations:
                    if violation.rule_type == "AGE_VERIFICATION":
                        self.record_audit(
                            db,
                            event_type="AGE_GATE_BLOCKED",
                            actor_role=actor_role,
                            tab_id=tab.tab_id,
                            session_id=session_id,
                            payload={"reason": violation.reason},
                        )
                    elif violation.rule_type == "PACING_CAP":
                        self.record_audit(
                            db,
                            event_type="PACING_CAP_TRIGGERED",
                            actor_role=actor_role,
                            tab_id=tab.tab_id,
                            session_id=session_id,
                            payload={"projected_std_drinks": result.projected_standard_drinks},
                        )
                db.commit()

                if result.should_escalate:
                    reasons = ", ".join(v.rule_type for v in result.violations if v.escalate)
                    summary = f"Safety gate blocked order on {tab.table_id}: {reasons}."
                    esc = await self.create_escalation(
                        db,
                        EscalateRequest(
                            reason=reasons[:128],
                            table_id=tab.table_id,
                            transcript_summary=summary,
                            session_id=session_id,
                        ),
                        actor_role="service_orchestrator",
                    )
                    esc_id = esc.ticket_id
                metrics.inc_counter(
                    "smartbar_tool_call_total",
                    {"tool_name": "validate_order", "status": "blocked"},
                )
            else:
                db.commit()
                metrics.inc_counter(
                    "smartbar_tool_call_total",
                    {"tool_name": "validate_order", "status": "ok"},
                )

            return ValidateOrderResponse(
                allowed=result.allowed,
                violations=result.violations,
                computed_total=result.computed_total,
                projected_standard_drinks=result.projected_standard_drinks,
                escalation_ticket_id=esc_id,
            )

    def update_tab(
        self,
        db: SASession,
        *,
        tab_id: UUID,
        req: UpdateTabRequest,
        idempotency_key: str,
    ) -> UpdateTabResponse:
        """Idempotently mutate tab line items using authoritative backend pricing."""
        cached = self.cache.get_idempotency(idempotency_key)
        if cached is not None:
            metrics.inc_counter("smartbar_idempotency_replays_total", {"endpoint": "update_tab"})
            cached["idempotency_replayed"] = True
            return UpdateTabResponse.model_validate(cached)

        tab = db.get(Tab, tab_id)
        if tab is None:
            raise ValueError(f"Tab {tab_id} not found")

        if req.action == "replace":
            existing = db.scalars(select(OrderLineItem).where(OrderLineItem.tab_id == tab_id)).all()
            for row in existing:
                db.delete(row)

        if req.action in ("add", "replace"):
            for idx, item_input in enumerate(req.line_items):
                menu_item = db.get(MenuItem, item_input.menu_item_id)
                if menu_item is None or not menu_item.in_stock:
                    raise ValueError(f"Menu item {item_input.menu_item_id} unavailable")
                line_key = f"{idempotency_key}:{idx}"
                db.add(
                    OrderLineItem(
                        tab_id=tab_id,
                        menu_item_id=menu_item.id,
                        quantity=item_input.quantity,
                        modifiers=item_input.modifiers,
                        unit_price=Decimal(menu_item.base_price),
                        idempotency_key=line_key,
                    )
                )
        elif req.action == "remove":
            remove_ids = {entry.menu_item_id for entry in req.line_items}
            rows = db.scalars(
                select(OrderLineItem).where(
                    OrderLineItem.tab_id == tab_id,
                    OrderLineItem.menu_item_id.in_(remove_ids),
                )
            ).all()
            for row in rows:
                db.delete(row)

        tab.updated_at = datetime.now(UTC)
        db.commit()

        lines = db.scalars(select(OrderLineItem).where(OrderLineItem.tab_id == tab_id)).all()
        response = UpdateTabResponse(
            tab_id=tab.tab_id,
            status=tab.status,
            line_items=[
                TabLineDTO(
                    line_id=line.line_id,
                    menu_item_id=line.menu_item_id,
                    quantity=line.quantity,
                    unit_price=Decimal(line.unit_price),
                    modifiers=dict(line.modifiers or {}),
                )
                for line in lines
            ],
        )
        self.cache.set_idempotency(
            idempotency_key,
            response.model_dump(mode="json"),
            self.settings.idempotency_ttl_seconds,
        )
        metrics.inc_counter("smartbar_tool_call_total", {"tool_name": "update_tab", "status": "ok"})
        return response

    async def submit_to_bar(
        self,
        db: SASession,
        *,
        req: SubmitOrderRequest,
        idempotency_key: str,
        session_id: UUID | None,
        actor_role: str,
    ) -> SubmitOrderResponse:
        """Enforce hard safety gates, commit idempotently, push to POS and KDS."""
        cached = self.cache.get_idempotency(idempotency_key)
        if cached is not None:
            metrics.inc_counter("smartbar_idempotency_replays_total", {"endpoint": "submit_to_bar"})
            self.record_audit(
                db,
                event_type="ORDER_IDEMPOTENCY_REPLAY",
                actor_role=actor_role,
                tab_id=req.tab_id,
                session_id=session_id,
                payload={"idempotency_key_hash": str(uuid4())[:8]},
            )
            db.commit()
            cached["idempotency_replayed"] = True
            return SubmitOrderResponse.model_validate(cached)

        tab = db.get(Tab, req.tab_id)
        if tab is None:
            raise ValueError(f"Tab {req.tab_id} not found")

        if req.items:
            items_to_check = req.items
        else:
            existing_lines = db.scalars(
                select(OrderLineItem).where(OrderLineItem.tab_id == req.tab_id)
            ).all()
            items_to_check = [
                OrderItemInput(
                    menu_item_id=line.menu_item_id,
                    quantity=line.quantity,
                    modifiers=dict(line.modifiers or {}),
                )
                for line in existing_lines
            ]
        if not items_to_check:
            raise ValueError("Cannot submit an empty order")

        result = self.guardrails.evaluate_order(
            db,
            tab=tab,
            items=items_to_check,
            exclude_allergens=req.exclude_allergens,
            guest_message=req.guest_message,
        )
        if not result.allowed:
            esc_id: UUID | None = None
            if result.should_escalate:
                reasons = ", ".join(v.rule_type for v in result.violations if v.escalate)
                esc = await self.create_escalation(
                    db,
                    EscalateRequest(
                        reason=reasons[:128],
                        table_id=tab.table_id,
                        transcript_summary=f"Order submission blocked: {reasons}.",
                        session_id=session_id,
                    ),
                    actor_role="service_orchestrator",
                )
                esc_id = esc.ticket_id
            blocked_resp = SubmitOrderResponse(
                submitted=False,
                tab_id=tab.tab_id,
                status=tab.status,
                computed_total=result.computed_total,
                escalation_ticket_id=esc_id,
                violations=result.violations,
            )
            metrics.inc_counter(
                "smartbar_tool_call_total", {"tool_name": "submit_to_bar", "status": "blocked"}
            )
            return blocked_resp

        # Persist line items when provided directly in submit request.
        menu_items_map: dict[UUID, MenuItem] = {}
        grouped_items: dict[PrepStation, list[dict[str, Any]]] = defaultdict(list)
        for idx, entry in enumerate(items_to_check):
            menu_item = db.get(MenuItem, entry.menu_item_id)
            if menu_item is None:
                continue
            menu_items_map[menu_item.id] = menu_item
            if req.items:
                db.add(
                    OrderLineItem(
                        tab_id=tab.tab_id,
                        menu_item_id=menu_item.id,
                        quantity=entry.quantity,
                        modifiers=entry.modifiers,
                        unit_price=Decimal(menu_item.base_price),
                        idempotency_key=f"{idempotency_key}:submit:{idx}",
                    )
                )
            grouped_items[menu_item.prep_station].append(
                {
                    "menu_item_id": str(menu_item.id),
                    "name": menu_item.name,
                    "quantity": entry.quantity,
                    "modifiers": entry.modifiers,
                }
            )

        tab.status = TabStatus.PREPARING
        tab.std_drinks_total = result.projected_standard_drinks
        self.record_audit(
            db,
            event_type="ORDER_SUBMITTED",
            actor_role=actor_role,
            tab_id=tab.tab_id,
            session_id=session_id,
            payload={
                "computed_total": str(result.computed_total),
                "projected_std_drinks": result.projected_standard_drinks,
            },
        )
        db.commit()

        pos_mode = await self.pos.submit_order(
            idempotency_key=idempotency_key,
            payload={
                "tab_id": str(tab.tab_id),
                "table_id": tab.table_id,
                "priority": req.priority,
                "notes": req.notes,
                "total": str(result.computed_total),
            },
        )

        stations = sorted(grouped_items.keys(), key=lambda s: s.value)
        for station in stations:
            ticket = self.kds.add_ticket(
                tab_id=str(tab.tab_id),
                table_id=tab.table_id,
                prep_station=station,
                items=grouped_items[station],
                priority=req.priority,
                notes=req.notes,
            )
            await self.kds.broadcast("ORDER_SUBMITTED", ticket.model_dump(mode="json"))

        response = SubmitOrderResponse(
            submitted=True,
            tab_id=tab.tab_id,
            status=tab.status,
            computed_total=result.computed_total,
            prep_stations=stations,
            pos_mode=pos_mode,
        )
        self.cache.set_idempotency(
            idempotency_key,
            response.model_dump(mode="json"),
            self.settings.idempotency_ttl_seconds,
        )
        metrics.inc_counter(
            "smartbar_tool_call_total", {"tool_name": "submit_to_bar", "status": "ok"}
        )
        return response
