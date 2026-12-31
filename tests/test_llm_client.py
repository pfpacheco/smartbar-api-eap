"""Tests for active OpenAI-compatible HTTP LLM client and orchestrator fallback."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from smartbar.config import Settings
from smartbar.db import InMemoryCacheAdapter
from smartbar.main import create_app
from smartbar.models import MenuItem, PrepStation, Session, SessionChannel, Tab, TabStatus
from smartbar.observability import metrics
from smartbar.services.llm_client import LLMClient


class _FakeSSEStream(httpx.AsyncByteStream):
    def __init__(self, lines: list[str]) -> None:
        self._payload = ("\n".join(lines) + "\n").encode()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._payload


def _create_session_and_menu(app: FastAPI) -> tuple[UUID, str]:
    db = next(app.state.container.db.session())
    try:
        item = MenuItem(
            name="Yuzu Spritz Zero",
            category="mocktail",
            base_price=Decimal(9.00),
            abv=0.0,
            standard_drinks=0.0,
            flavor_tags=["citrus", "refreshing"],
            in_stock=True,
            prep_station=PrepStation.MOCKTAIL,
        )
        tab = Tab(table_id="T-20", status=TabStatus.OPEN, guest_verified_age=False)
        db.add_all([item, tab])
        db.flush()
        session = Session(
            tab_id=tab.tab_id,
            channel=SessionChannel.QR_WEB,
            language="en",
            expires_at=datetime.now(UTC) + timedelta(hours=4),
        )
        db.add(session)
        db.commit()
        return session.session_id, tab.table_id
    finally:
        db.close()


@pytest.mark.asyncio
async def test_llm_client_streams_tokens_and_delimits_untrusted_input() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content.decode()
        stream = _FakeSSEStream(
            [
                f"data: {json.dumps({'choices': [{'delta': {'content': 'Try '}}]})}",
                f"data: {json.dumps({'choices': [{'delta': {'content': 'Yuzu Spritz Zero!'}}]})}",
                "data: [DONE]",
            ]
        )
        return httpx.Response(200, stream=stream)

    settings = await define_llm_settings()
    metrics.reset()
    client = LLMClient(settings, transport=httpx.MockTransport(handler))
    app = create_app(settings, cache=InMemoryCacheAdapter(), create_schema=True)
    app.state.container.llm_client = client
    app.state.container.llm.llm_client = client
    try:
        session_id, table_id = _create_session_and_menu(app)
        db = next(app.state.container.db.session())
        try:
            events = [
                ev
                async for ev in app.state.container.llm.stream_chat(
                    db,
                    session_id=session_id,
                    table_id=table_id,
                    message="Something citrus",
                )
            ]
        finally:
            db.close()

        joined = "".join(events)
        assert '"type": "meta"' in joined
        assert '"model": "qwen2.5:0.5b"' in joined
        assert "Try " in joined
        assert "Yuzu Spritz Zero!" in joined
        assert '"type": "tool_result"' in joined
        assert "<guest_input>\\nSomething citrus\\n</guest_input>" in captured["body"]
    finally:
        app.state.container.db.dispose()


async def define_llm_settings() -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        jwt_secret_key="test-secret-key-at-least-32-bytes-long",
        llm_enabled=True,
        llm_base_url="http://llm-mock/v1",
        llm_model_id="qwen2.5:0.5b",
    )


@pytest.mark.asyncio
async def test_llm_error_triggers_static_menu_fallback() -> None:
    def failing_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("LLM timed out")

    settings = Settings(
        database_url="sqlite:///:memory:",
        jwt_secret_key="test-secret-key-at-least-32-bytes-long",
        llm_enabled=True,
        llm_base_url="http://llm-mock/v1",
        llm_model_id="qwen2.5:0.5b",
    )
    metrics.reset()
    client = LLMClient(settings, transport=httpx.MockTransport(failing_handler))
    app = create_app(settings, cache=InMemoryCacheAdapter(), create_schema=True)
    app.state.container.llm_client = client
    app.state.container.llm.llm_client = client
    try:
        session_id, table_id = _create_session_and_menu(app)
        db = next(app.state.container.db.session())
        try:
            events = [
                ev
                async for ev in app.state.container.llm.stream_chat(
                    db,
                    session_id=session_id,
                    table_id=table_id,
                    message="Hi",
                )
            ]
        finally:
            db.close()

        joined = "".join(events)
        assert "static_menu_fallback" in joined
        assert "Yuzu Spritz Zero" in joined
        assert metrics.get_counter_total("smartbar_static_fallback_total") == 1
    finally:
        app.state.container.db.dispose()
