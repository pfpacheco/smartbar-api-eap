"""FastAPI dependency wiring for DB sessions, services, auth, and RBAC."""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy.orm import Session as SASession

from smartbar.config import Settings
from smartbar.db import CacheAdapter, DatabaseManager, ElasticsearchAdapter
from smartbar.security import AuthPrincipal, Role, decode_access_token
from smartbar.services import (
    AnalyticsService,
    GuardrailEngine,
    KDSService,
    LLMClient,
    LLMOrchestrator,
    MenuService,
    OrderService,
    POSConnector,
)

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class AppContainer:
    """Shared application service container attached to app.state."""

    settings: Settings
    db: DatabaseManager
    cache: CacheAdapter
    es: ElasticsearchAdapter
    guardrails: GuardrailEngine
    menu: MenuService
    kds: KDSService
    pos: POSConnector
    orders: OrderService
    llm_client: LLMClient
    llm: LLMOrchestrator
    analytics: AnalyticsService


def get_container(request: Request) -> AppContainer:
    container: AppContainer = request.app.state.container
    return container


ContainerDep = Annotated[AppContainer, Depends(get_container)]


def get_db(container: ContainerDep) -> Generator[SASession]:
    yield from container.db.session()


DBSessionDep = Annotated[SASession, Depends(get_db)]

BearerCredsDep = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]


def get_principal(
    credentials: BearerCredsDep,
    container: ContainerDep,
) -> AuthPrincipal:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    try:
        return decode_access_token(container.settings, credentials.credentials)
    except (InvalidTokenError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc


PrincipalDep = Annotated[AuthPrincipal, Depends(get_principal)]


def require_roles(*allowed_roles: Role) -> Callable[..., AuthPrincipal]:
    def dependency(principal: PrincipalDep) -> AuthPrincipal:
        if principal.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{principal.role.value}' is not authorized for this endpoint",
            )
        return principal

    return dependency


def require_idempotency_key(
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> str:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    return idempotency_key.strip()


IdempotencyKeyDep = Annotated[str, Depends(require_idempotency_key)]

GuestOrAnyDep = Annotated[
    AuthPrincipal,
    Depends(require_roles(Role.GUEST, Role.BARTENDER, Role.VENUE_ADMIN, Role.SERVICE_ORCHESTRATOR)),
]
GuestOrServiceDep = Annotated[
    AuthPrincipal,
    Depends(require_roles(Role.GUEST, Role.SERVICE_ORCHESTRATOR)),
]
StaffDep = Annotated[AuthPrincipal, Depends(require_roles(Role.BARTENDER, Role.VENUE_ADMIN))]
EscalationActorDep = Annotated[
    AuthPrincipal,
    Depends(require_roles(Role.SERVICE_ORCHESTRATOR, Role.VENUE_ADMIN)),
]
