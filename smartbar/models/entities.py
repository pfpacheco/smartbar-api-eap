"""SQLAlchemy 2.x declarative ORM models representing spec.yml SQL tables."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from smartbar.models.enums import PrepStation, SessionChannel, TabStatus


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared declarative base for all Smart Bar ORM models."""


class MenuItem(Base):
    """Authoritative drink/food menu item catalog record."""

    __tablename__ = "menu_items"
    __table_args__ = (Index("idx_menu_in_stock", "in_stock"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    base_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    abv: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    standard_drinks: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    flavor_tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    in_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    prep_station: Mapped[PrepStation] = mapped_column(
        SAEnum(PrepStation, name="prep_station", native_enum=False),
        nullable=False,
        default=PrepStation.COCKTAIL,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    ingredient_links: Mapped[list[MenuItemIngredient]] = relationship(
        back_populates="menu_item",
        cascade="all, delete-orphan",
    )
    ingredients: Mapped[list[Ingredient]] = relationship(
        secondary="menu_item_ingredients",
        back_populates="menu_items",
        viewonly=True,
    )
    order_line_items: Mapped[list[OrderLineItem]] = relationship(back_populates="menu_item")


class Ingredient(Base):
    """Authoritative ingredient record with standardized allergen code."""

    __tablename__ = "ingredients"
    __table_args__ = (Index("idx_ingredients_allergen_code", "allergen_code"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    allergen_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal(0))

    menu_item_links: Mapped[list[MenuItemIngredient]] = relationship(
        back_populates="ingredient",
        cascade="all, delete-orphan",
    )
    menu_items: Mapped[list[MenuItem]] = relationship(
        secondary="menu_item_ingredients",
        back_populates="ingredients",
        viewonly=True,
    )


class MenuItemIngredient(Base):
    """Association entity linking MenuItem recipes to Ingredient quantities."""

    __tablename__ = "menu_item_ingredients"

    menu_item_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("menu_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    ingredient_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ingredients.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    quantity_ml: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    menu_item: Mapped[MenuItem] = relationship(back_populates="ingredient_links")
    ingredient: Mapped[Ingredient] = relationship(back_populates="menu_item_links")


class Tab(Base):
    """Open or historical guest tab at a venue table."""

    __tablename__ = "tabs"
    __table_args__ = (Index("idx_tabs_table_status", "table_id", "status"),)

    tab_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    table_id: Mapped[str] = mapped_column(String(64), nullable=False)
    guest_verified_age: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[TabStatus] = mapped_column(
        SAEnum(TabStatus, name="tab_status", native_enum=False),
        nullable=False,
        default=TabStatus.OPEN,
    )
    std_drinks_total: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    order_line_items: Mapped[list[OrderLineItem]] = relationship(
        back_populates="tab",
        cascade="all, delete-orphan",
    )
    sessions: Mapped[list[Session]] = relationship(back_populates="tab")


class OrderLineItem(Base):
    """Confirmed or staged order line item tied to a tab and idempotency key."""

    __tablename__ = "order_line_items"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_order_line_idempotency_key"),)

    line_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tab_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tabs.tab_id", ondelete="CASCADE"),
        nullable=False,
    )
    menu_item_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("menu_items.id", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    modifiers: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )

    tab: Mapped[Tab] = relationship(back_populates="order_line_items")
    menu_item: Mapped[MenuItem] = relationship(back_populates="order_line_items")


class Session(Base):
    """Guest chat/voice session bound to a tab."""

    __tablename__ = "sessions"

    session_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    tab_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tabs.tab_id", ondelete="CASCADE"),
        nullable=False,
    )
    channel: Mapped[SessionChannel] = mapped_column(
        SAEnum(SessionChannel, name="session_channel", native_enum=False),
        nullable=False,
        default=SessionChannel.QR_WEB,
    )
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalation_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ai_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    tab: Mapped[Tab] = relationship(back_populates="sessions")
    escalation_tickets: Mapped[list[EscalationTicket]] = relationship(back_populates="session")


class PolicyRule(Base):
    """Configurable responsible-service policy rule."""

    __tablename__ = "policy_rules"

    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rule_type: Mapped[str] = mapped_column(String(64), nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )


class EscalationTicket(Base):
    """Human-in-the-loop escalation ticket surfaced on the staff KDS console."""

    __tablename__ = "escalation_tickets"

    ticket_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.session_id", ondelete="CASCADE"),
        nullable=False,
    )
    table_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(String(128), nullable=False)
    ai_summary: Mapped[str] = mapped_column(Text, nullable=False)
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )

    session: Mapped[Session] = relationship(back_populates="escalation_tickets")


class AuditEvent(Base):
    """Append-only safety and security audit event (90-day retention)."""

    __tablename__ = "audit_events"

    event_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    tab_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tabs.tab_id", ondelete="SET NULL"),
        nullable=True,
    )
    session_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.session_id", ondelete="SET NULL"),
        nullable=True,
    )
    payload_redacted: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
