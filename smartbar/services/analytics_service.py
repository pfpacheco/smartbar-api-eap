"""FR-007 Anonymized Operational Analytics & Reporting."""

from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session as SASession

from smartbar.models import EscalationTicket, MenuItem, OrderLineItem
from smartbar.observability import metrics
from smartbar.schemas.api import AnalyticsSummaryResponse


class AnalyticsService:
    """Computes anonymized pilot KPIs with zero raw guest PII."""

    def summary(self, db: SASession) -> AnalyticsSummaryResponse:
        order_volume = int(db.scalar(select(func.count(OrderLineItem.line_id))) or 0)
        escalation_count = int(db.scalar(select(func.count(EscalationTicket.ticket_id))) or 0)
        escalation_rate = (
            round((escalation_count / order_volume) * 100.0, 2) if order_volume > 0 else 0.0
        )

        # Aggregate popular flavor tags across ordered menu items.
        rows = db.execute(
            select(MenuItem.flavor_tags, OrderLineItem.quantity).join(
                OrderLineItem, OrderLineItem.menu_item_id == MenuItem.id
            )
        ).all()
        tag_counts: Counter[str] = Counter()
        for tags, qty in rows:
            for tag in tags or []:
                tag_counts[str(tag).lower()] += int(qty)

        popular_pairings = [
            {"tag": tag, "count": count} for tag, count in tag_counts.most_common(10)
        ]

        return AnalyticsSummaryResponse(
            order_volume=order_volume,
            escalation_count=escalation_count,
            escalation_rate_pct=escalation_rate,
            static_fallback_count=metrics.get_counter_total("smartbar_static_fallback_total"),
            chat_ttft_p50_ms=metrics.percentile("smartbar_chat_ttft_ms", 50.0),
            chat_ttft_p95_ms=metrics.percentile("smartbar_chat_ttft_ms", 95.0),
            popular_pairings=popular_pairings,
            metrics=metrics.snapshot(),
        )
