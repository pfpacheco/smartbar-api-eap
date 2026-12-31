"""Lean OpenAI-compatible HTTP LLM client (Ollama, vLLM, TGI, or ZDR API)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from smartbar.config import Settings


class LLMClient:
    """Streams chat completions from an OpenAI-compatible /v1 endpoint."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.base_url = settings.llm_base_url.rstrip("/")
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"
        return headers

    def ping(self) -> bool:
        """Return True when the configured LLM runtime responds on /models."""
        if not self.settings.llm_enabled:
            return False
        try:
            with httpx.Client(timeout=1.5) as client:
                resp = client.get(f"{self.base_url}/models", headers=self._headers())
                return resp.status_code == 200
        except httpx.HTTPError, OSError:
            return False

    async def stream_chat_completion(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> AsyncIterator[str]:
        """Yield text deltas streamed from POST {base_url}/chat/completions."""
        payload: dict[str, Any] = {
            "model": self.settings.llm_model_id,
            "stream": True,
            "temperature": 0.2,
            "max_tokens": 256,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        timeout = httpx.Timeout(self.settings.llm_timeout_seconds)
        async with (
            httpx.AsyncClient(timeout=timeout, transport=self._transport) as client,
            client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=self._headers(),
            ) as response,
        ):
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    break
                chunk = json.loads(raw)
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if isinstance(content, str) and content:
                    yield content
