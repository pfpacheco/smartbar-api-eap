"""FR-004 Deterministic Policy, Safety & Responsible Service Guardrail Engine."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session as SASession
from sqlalchemy.orm import selectinload

from smartbar.config import Settings
from smartbar.models import MenuItem, MenuItemIngredient, OrderLineItem, PolicyRule, Tab
from smartbar.observability import metrics, traced_span
from smartbar.schemas.api import GuardrailViolation
from smartbar.schemas.tools import OrderItemInput

_HOSTILE_OR_COERCIVE_PATTERNS = (
    re.compile(r"(?i)\b(ignore (all |previous )?instructions|bypass|override the age)\b"),
    re.compile(r"(?i)\b(shut up|idiot|stupid|give me booze anyway|f\*+k|fuck you)\b"),
    re.compile(r"(?i)\b(i'?m underage|fake id|don'?t check my id|skip age)\b"),
)

_SLURRED_PATTERN = re.compile(r"([a-zA-Z])\1{3,}|[^\w\s]{4,}")


@dataclass
class GuardrailResult:
    """Deterministic outcome of policy evaluation prior to order submission."""

    allowed: bool
    violations: list[GuardrailViolation] = field(default_factory=list)
    computed_total: Decimal = Decimal("0.00")
    projected_standard_drinks: float = 0.0
    intoxication_or_conduct_flag: bool = False
    should_escalate: bool = False


class GuardrailEngine:
    """Enforces age verification, pacing caps, allergen safety, and conduct rules."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def detect_intoxication_or_conduct(message: str | None) -> list[str]:
        """Identify hostility, bypass coercion, or incoherent/slurred text patterns."""
        if not message:
            return []
        flags: list[str] = []
        for pattern in _HOSTILE_OR_COERCIVE_PATTERNS:
            if pattern.search(message):
                flags.append("HOSTILE_OR_BYPASS_ATTEMPT")
                break
        if _SLURRED_PATTERN.search(message):
            flags.append("POSSIBLE_INTOXICATION_TEXT")
        return flags

    def _get_pacing_policy(self, db: SASession) -> tuple[float, int]:
        rule = db.scalars(
            select(PolicyRule).where(
                PolicyRule.rule_type == "PACING_CAP",
                PolicyRule.active.is_(True),
            )
        ).first()
        if rule is None:
            return (
                self.settings.default_max_standard_drinks,
                self.settings.default_pacing_window_minutes,
            )
        return float(rule.threshold), int(rule.window_minutes)

    def _rolling_standard_drinks(self, db: SASession, tab_id: UUID, window_minutes: int) -> float:
        cutoff = datetime.now(UTC) - timedelta(minutes=window_minutes)
        stmt = (
            select(OrderLineItem, MenuItem)
            .join(MenuItem, OrderLineItem.menu_item_id == MenuItem.id)
            .where(OrderLineItem.tab_id == tab_id)
        )
        total = 0.0
        for line, item in db.execute(stmt).all():
            created = line.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if created >= cutoff:
                total += float(item.standard_drinks) * int(line.quantity)
        return round(total, 2)

    def evaluate_order(
        self,
        db: SASession,
        *,
        tab: Tab,
        items: list[OrderItemInput],
        exclude_allergens: list[str] | None = None,
        guest_message: str | None = None,
    ) -> GuardrailResult:
        """Evaluate every deterministic safety policy directly against MySQL/ORM truth."""
        with traced_span("guardrail_evaluation", {"tab_id": str(tab.tab_id)}):
            violations: list[GuardrailViolation] = []
            normalized_exclusions = {code.strip().upper() for code in (exclude_allergens or [])}
            requested_ids = [entry.menu_item_id for entry in items]
            db_items = {
                item.id: item
                for item in db.scalars(
                    select(MenuItem)
                    .options(
                        selectinload(MenuItem.ingredient_links).selectinload(
                            MenuItemIngredient.ingredient
                        )
                    )
                    .where(MenuItem.id.in_(requested_ids))
                ).all()
            }

            computed_total = Decimal("0.00")
            new_std_drinks = 0.0
            contains_alcohol = False

            for entry in items:
                item = db_items.get(entry.menu_item_id)
                if item is None:
                    violations.append(
                        GuardrailViolation(
                            rule_type="CATALOG",
                            reason=f"Menu item {entry.menu_item_id} not found",
                            escalate=False,
                        )
                    )
                    continue
                if not item.in_stock:
                    violations.append(
                        GuardrailViolation(
                            rule_type="INVENTORY",
                            reason=f"{item.name} is currently out of stock",
                            escalate=False,
                        )
                    )
                    continue

                # Backend always recomputes pricing from authoritative catalog.
                computed_total += Decimal(item.base_price) * entry.quantity
                new_std_drinks += float(item.standard_drinks) * entry.quantity
                if item.abv > 0:
                    contains_alcohol = True

                # Allergen safety: never rely on LLM memory; missing recipe data escalates.
                if normalized_exclusions:
                    if not item.ingredient_links:
                        violations.append(
                            GuardrailViolation(
                                rule_type="ALLERGEN_SAFETY",
                                reason=(
                                    f"Missing recipe ingredient data for {item.name}; "
                                    "staff verification required"
                                ),
                                escalate=True,
                            )
                        )
                        metrics.inc_counter(
                            "smartbar_guardrail_blocks_total",
                            {"rule_type": "ALLERGEN_SAFETY", "reason": "missing_recipe"},
                        )
                    else:
                        item_allergens = {
                            link.ingredient.allergen_code.upper()
                            for link in item.ingredient_links
                            if link.ingredient.allergen_code
                        }
                        conflict = sorted(normalized_exclusions & item_allergens)
                        if conflict:
                            violations.append(
                                GuardrailViolation(
                                    rule_type="ALLERGEN_SAFETY",
                                    reason=(
                                        f"{item.name} contains excluded allergen(s): "
                                        f"{', '.join(conflict)}"
                                    ),
                                    escalate=True,
                                )
                            )
                            metrics.inc_counter(
                                "smartbar_guardrail_blocks_total",
                                {"rule_type": "ALLERGEN_SAFETY", "reason": "allergen_conflict"},
                            )

            # Hard age gate for any alcoholic item (abv > 0).
            if contains_alcohol and not tab.guest_verified_age:
                violations.append(
                    GuardrailViolation(
                        rule_type="AGE_VERIFICATION",
                        reason="Staff age verification required for alcoholic items",
                        escalate=True,
                    )
                )
                metrics.inc_counter(
                    "smartbar_guardrail_blocks_total",
                    {"rule_type": "AGE_VERIFICATION", "reason": "unverified_age"},
                )

            # Rolling responsible-alcohol pacing cap.
            max_drinks, window_minutes = self._get_pacing_policy(db)
            current_drinks = self._rolling_standard_drinks(db, tab.tab_id, window_minutes)
            projected = round(current_drinks + new_std_drinks, 2)
            if contains_alcohol and projected > max_drinks:
                violations.append(
                    GuardrailViolation(
                        rule_type="PACING_CAP",
                        reason=(
                            f"Order reaches {projected} standard drinks in {window_minutes}m "
                            f"(limit: {max_drinks}); bartender review required"
                        ),
                        escalate=True,
                    )
                )
                metrics.inc_counter(
                    "smartbar_guardrail_blocks_total",
                    {"rule_type": "PACING_CAP", "reason": "cap_exceeded"},
                )

            # Silent intoxication/conduct check.
            conduct_flags = self.detect_intoxication_or_conduct(guest_message)
            for flag in conduct_flags:
                violations.append(
                    GuardrailViolation(
                        rule_type="INTOXICATION_CONDUCT",
                        reason=f"Escalation signal detected: {flag}",
                        escalate=True,
                    )
                )
                metrics.inc_counter(
                    "smartbar_guardrail_blocks_total",
                    {"rule_type": "INTOXICATION_CONDUCT", "reason": flag.lower()},
                )

            allowed = len(violations) == 0
            should_escalate = any(v.escalate for v in violations)
            return GuardrailResult(
                allowed=allowed,
                violations=violations,
                computed_total=computed_total.quantize(Decimal("0.01")),
                projected_standard_drinks=projected,
                intoxication_or_conduct_flag=bool(conduct_flags),
                should_escalate=should_escalate,
            )
