"""JWT authentication, RBAC roles, and sliding-window rate limiting."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import jwt

from smartbar.config import Settings


class Role(StrEnum):
    """Authorization roles defined in spec.yml security_constraints."""

    GUEST = "guest"
    BARTENDER = "bartender"
    VENUE_ADMIN = "venue_admin"
    SERVICE_ORCHESTRATOR = "service_orchestrator"


@dataclass(frozen=True)
class AuthPrincipal:
    """Verified JWT principal extracted from Authorization header."""

    sub: str
    role: Role
    table_id: str | None = None
    session_id: str | None = None
    tab_id: str | None = None


def create_access_token(
    settings: Settings,
    *,
    subject: str,
    role: Role,
    table_id: str | None = None,
    session_id: str | None = None,
    tab_id: str | None = None,
    ttl_seconds: int | None = None,
) -> str:
    """Sign a short-lived JWT bound to role and optional table/session context."""
    now = datetime.now(UTC)
    if ttl_seconds is None:
        ttl_seconds = (
            settings.guest_session_ttl_seconds
            if role == Role.GUEST
            else settings.staff_token_ttl_seconds
        )
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role.value,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
    }
    if table_id is not None:
        payload["table_id"] = table_id
    if session_id is not None:
        payload["session_id"] = session_id
    if tab_id is not None:
        payload["tab_id"] = tab_id
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(settings: Settings, token: str) -> AuthPrincipal:
    """Verify and parse a signed JWT into an AuthPrincipal."""
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )
    role = Role(payload["role"])
    return AuthPrincipal(
        sub=str(payload["sub"]),
        role=role,
        table_id=payload.get("table_id"),
        session_id=payload.get("session_id"),
        tab_id=payload.get("tab_id"),
    )


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter mirroring Redis ratelimit:{scope}:{id}."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, scope: str, identifier: str, limit: int, window_seconds: int = 60) -> bool:
        key = f"ratelimit:{scope}:{identifier}"
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
