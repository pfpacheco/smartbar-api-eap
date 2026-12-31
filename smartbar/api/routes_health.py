"""Kubernetes startup, readiness, and liveness health probe endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from smartbar.api.deps import ContainerDep
from smartbar.schemas.api import HealthResponse

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/startup", response_model=HealthResponse)
def startup_probe() -> HealthResponse:
    return HealthResponse(status="ok", checks={"app": "started"})


@router.get("/live", response_model=HealthResponse)
def liveness_probe() -> HealthResponse:
    return HealthResponse(status="ok", checks={"process": "alive"})


@router.get("/ready", response_model=HealthResponse)
def readiness_probe(response: Response, container: ContainerDep) -> HealthResponse:
    db_ok = container.db.ping()
    cache_ok = container.cache.ping()
    es_ok = container.es.ping()
    llm_ok = container.llm_client.ping()

    # Degrade discovery to MySQL if Elasticsearch is unavailable (per spec.yml).
    es_status = (
        "ok" if es_ok else ("disabled" if not container.es.enabled else "degraded_mysql_fallback")
    )
    llm_status = (
        "ok"
        if llm_ok
        else ("disabled" if not container.settings.llm_enabled else "degraded_static_fallback")
    )
    checks = {
        "mysql": "ok" if db_ok else "error",
        "redis": "ok" if cache_ok else "error",
        "elasticsearch": es_status,
        "llm": llm_status,
    }
    if not (db_ok and cache_ok):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="unhealthy", checks=checks)
    degraded = es_status == "degraded_mysql_fallback" or llm_status == "degraded_static_fallback"
    overall = "degraded" if degraded else "ok"
    return HealthResponse(status=overall, checks=checks)
