"""FR-005 Real-time KDS Ticket Queue and Staff Escalation Broadcaster."""

from __future__ import annotations

import threading
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect

from smartbar.models.enums import PrepStation
from smartbar.observability import metrics, traced_span
from smartbar.schemas.api import KDSTicketDTO


class KDSService:
    """Groups confirmed tickets by PrepStation and broadcasts updates over WebSockets."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tickets: dict[PrepStation, list[KDSTicketDTO]] = defaultdict(list)
        self._connections: list[WebSocket] = []

    def add_ticket(
        self,
        *,
        tab_id: str,
        table_id: str,
        prep_station: PrepStation,
        items: list[dict[str, Any]],
        priority: str = "normal",
        notes: str | None = None,
    ) -> KDSTicketDTO:
        ticket = KDSTicketDTO(
            ticket_id=str(uuid4()),
            tab_id=tab_id,
            table_id=table_id,
            prep_station=prep_station,
            items=items,
            priority=priority,
            notes=notes,
            created_at=datetime.now(UTC).isoformat(),
        )
        with self._lock:
            self._tickets[prep_station].append(ticket)
        return ticket

    def list_tickets_grouped(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return {
                station.value: [t.model_dump(mode="json") for t in self._tickets.get(station, [])]
                for station in PrepStation
            }

    async def register_ws(self, ws: WebSocket) -> None:
        await ws.accept()
        with self._lock:
            self._connections.append(ws)

    def unregister_ws(self, ws: WebSocket) -> None:
        with self._lock:
            if ws in self._connections:
                self._connections.remove(ws)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        """Push real-time ticket/escalation event to connected bartender tablets."""
        with traced_span("kds_ws_broadcast", {"event_type": event_type}) as timing:
            message = {"event_type": event_type, "payload": payload}
            with self._lock:
                targets = list(self._connections)
            stale: list[WebSocket] = []
            for ws in targets:
                try:
                    await ws.send_json(message)
                except WebSocketDisconnect, RuntimeError, OSError:
                    stale.append(ws)
            for ws in stale:
                self.unregister_ws(ws)
            metrics.observe_histogram("smartbar_kds_push_ms", timing["latency_ms"])
