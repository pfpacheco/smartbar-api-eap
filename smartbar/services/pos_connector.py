"""FR-006 POS / Tab Integration Connector with standalone KDS-only fallback."""

from __future__ import annotations

from typing import Any

import httpx

from smartbar.config import Settings
from smartbar.logging import get_logger
from smartbar.observability import metrics, traced_span

logger = get_logger("smartbar.pos")


class POSConnector:
    """Sends idempotent order tickets to venue POS, or falls back to standalone KDS mode."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def submit_order(
        self,
        *,
        idempotency_key: str,
        payload: dict[str, Any],
    ) -> str:
        """Submit order to POS webhook; return 'pos_webhook' or 'standalone_kds'."""
        if self.settings.pos_standalone_kds_mode or not self.settings.pos_webhook_url:
            return "standalone_kds"

        with traced_span("pos_webhook_call") as timing:
            status_code = "error"
            try:
                async with httpx.AsyncClient(timeout=self.settings.pos_timeout_seconds) as client:
                    response = await client.post(
                        self.settings.pos_webhook_url,
                        json=payload,
                        headers={"Idempotency-Key": idempotency_key},
                    )
                    status_code = str(response.status_code)
                    response.raise_for_status()
                metrics.observe_histogram(
                    "smartbar_pos_webhook_latency_ms",
                    timing["latency_ms"],
                    {"status_code": status_code},
                )
                return "pos_webhook"
            except (httpx.HTTPError, OSError) as exc:
                metrics.observe_histogram(
                    "smartbar_pos_webhook_latency_ms",
                    timing["latency_ms"],
                    {"status_code": status_code},
                )
                logger.warning(
                    "pos_webhook_fallback_to_kds",
                    error=str(exc),
                    status_code=status_code,
                )
                return "standalone_kds"
