"""API DTO schemas for auth, chat, menu, KDS, analytics, and health endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from smartbar.models.enums import PrepStation, SessionChannel, TabStatus
from smartbar.security import Role


class GuestSessionCreateRequest(BaseModel):
    table_id: str = Field(min_length=1, max_length=64)
    channel: SessionChannel = SessionChannel.QR_WEB
    language: str = Field(default="en", min_length=2, max_length=16)


class GuestSessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    session_id: UUID
    tab_id: UUID
    table_id: str
    role: Role = Role.GUEST


class StaffTokenRequest(BaseModel):
    staff_id: str = Field(min_length=1, max_length=128)
    role: Role = Role.BARTENDER


class StaffTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: Role


class StockToggleRequest(BaseModel):
    in_stock: bool


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    language: str | None = None
    exclude_allergens: list[str] = Field(default_factory=list)
    simulate_llm_timeout: bool = False


class GuardrailViolation(BaseModel):
    rule_type: str
    reason: str
    severity: str = "hard_block"
    escalate: bool = True


class ValidateOrderResponse(BaseModel):
    allowed: bool
    violations: list[GuardrailViolation] = Field(default_factory=list)
    computed_total: Decimal = Decimal("0.00")
    projected_standard_drinks: float = 0.0
    escalation_ticket_id: UUID | None = None


class TabLineDTO(BaseModel):
    line_id: UUID
    menu_item_id: UUID
    quantity: int
    unit_price: Decimal
    modifiers: dict[str, Any] = Field(default_factory=dict)


class UpdateTabResponse(BaseModel):
    tab_id: UUID
    status: TabStatus
    line_items: list[TabLineDTO]
    idempotency_replayed: bool = False


class SubmitOrderResponse(BaseModel):
    submitted: bool
    tab_id: UUID
    status: TabStatus
    computed_total: Decimal = Decimal("0.00")
    prep_stations: list[PrepStation] = Field(default_factory=list)
    pos_mode: str = "standalone_kds"
    escalation_ticket_id: UUID | None = None
    violations: list[GuardrailViolation] = Field(default_factory=list)
    idempotency_replayed: bool = False


class EscalationDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticket_id: UUID
    session_id: UUID
    table_id: str
    reason: str
    ai_summary: str
    claimed_by: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime


class KDSTicketDTO(BaseModel):
    ticket_id: str
    tab_id: str
    table_id: str
    prep_station: PrepStation
    items: list[dict[str, Any]]
    priority: str
    notes: str | None = None
    created_at: str


class ClaimEscalationRequest(BaseModel):
    staff_id: str = Field(min_length=1, max_length=128)


class PauseAIRequest(BaseModel):
    ai_paused: bool


class VerifyAgeRequest(BaseModel):
    guest_verified_age: bool = True


class PolicyOverrideRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class AnalyticsSummaryResponse(BaseModel):
    order_volume: int
    escalation_count: int
    escalation_rate_pct: float
    static_fallback_count: int
    chat_ttft_p50_ms: float | None
    chat_ttft_p95_ms: float | None
    popular_pairings: list[dict[str, Any]]
    metrics: dict[str, Any]


class HealthResponse(BaseModel):
    status: str
    checks: dict[str, str] = Field(default_factory=dict)
