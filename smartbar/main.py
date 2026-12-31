"""FastAPI application factory wired to spec.yml architecture and security."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp

from smartbar import __version__
from smartbar.api import (
    routes_analytics,
    routes_auth,
    routes_chat,
    routes_health,
    routes_kds,
    routes_menu,
    routes_orders,
)
from smartbar.api.deps import AppContainer
from smartbar.config import Settings, get_settings
from smartbar.db import (
    CacheAdapter,
    DatabaseManager,
    ElasticsearchAdapter,
    InMemoryCacheAdapter,
    RedisCacheAdapter,
)
from smartbar.logging import configure_logging, get_logger
from smartbar.observability import configure_tracing, current_trace_ids, traced_span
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


def build_container(
    settings: Settings,
    *,
    cache: CacheAdapter | None = None,
    es: ElasticsearchAdapter | None = None,
    llm_client: LLMClient | None = None,
) -> AppContainer:
    db = DatabaseManager(settings.database_url)
    resolved_cache: CacheAdapter
    if cache is not None:
        resolved_cache = cache
    elif settings.redis_enabled:
        resolved_cache = RedisCacheAdapter(settings.redis_url, settings.redis_idempotency_url)
    else:
        resolved_cache = InMemoryCacheAdapter()

    resolved_es = es or ElasticsearchAdapter(
        url=settings.elasticsearch_url,
        api_key=settings.elasticsearch_api_key,
        enabled=settings.elasticsearch_enabled,
        menu_index=settings.elasticsearch_menu_index,
        pairings_index=settings.elasticsearch_pairings_index,
    )
    guardrails = GuardrailEngine(settings)
    menu = MenuService(settings, resolved_cache, resolved_es)
    kds = KDSService()
    pos = POSConnector(settings)
    orders = OrderService(settings, resolved_cache, guardrails, kds, pos)
    resolved_llm_client = llm_client or LLMClient(settings)
    llm = LLMOrchestrator(settings, menu, orders, llm_client=resolved_llm_client)
    analytics = AnalyticsService()
    return AppContainer(
        settings=settings,
        db=db,
        cache=resolved_cache,
        es=resolved_es,
        guardrails=guardrails,
        menu=menu,
        kds=kds,
        pos=pos,
        orders=orders,
        llm_client=resolved_llm_client,
        llm=llm,
        analytics=analytics,
    )


def create_app(
    settings: Settings | None = None,
    *,
    cache: CacheAdapter | None = None,
    es: ElasticsearchAdapter | None = None,
    create_schema: bool = False,
) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(service_name=cfg.service_name, log_level=cfg.log_level)
    configure_tracing(cfg)
    logger = get_logger("smartbar.http")
    container = build_container(cfg, cache=cache, es=es)
    if create_schema:
        container.db.create_schema()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info("service_starting", environment=cfg.environment, version=__version__)
        try:
            yield
        finally:
            logger.info("service_shutting_down")
            container.db.dispose()

    smartbar_app = FastAPI(
        title="Smart Bar LLM Attendant MVP API",
        version=__version__,
        lifespan=lifespan,
    )
    smartbar_app.state.container = container

    def _cors_middleware(asgi_app: ASGIApp) -> CORSMiddleware:
        return CORSMiddleware(
            asgi_app,
            allow_origins=cfg.cors_allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        )

    smartbar_app.add_middleware(_cors_middleware)

    @smartbar_app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.perf_counter()
        with traced_span(
            "guest_http_request",
            {"http.method": request.method, "http.route": request.url.path},
        ):
            response = await call_next(request)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        response.headers["X-Content-Type-Options"] = "nosniff"
        trace_id, span_id = current_trace_ids()
        logger.info(
            "http_request_completed",
            event_type="HTTP_REQUEST",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            latency_ms=latency_ms,
            trace_id=trace_id,
            span_id=span_id,
        )
        return response

    @smartbar_app.get("/", tags=["meta"])
    async def root() -> dict[str, str]:
        return {"service": cfg.service_name, "version": __version__, "status": "ok"}

    smartbar_app.include_router(routes_health.router)
    smartbar_app.include_router(routes_auth.router)
    smartbar_app.include_router(routes_menu.router)
    smartbar_app.include_router(routes_orders.router)
    smartbar_app.include_router(routes_chat.router)
    smartbar_app.include_router(routes_kds.router)
    smartbar_app.include_router(routes_analytics.router)
    return smartbar_app


app = create_app()
