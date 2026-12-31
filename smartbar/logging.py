"""Structured JSON logging with PII and secret redaction."""

from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping
from datetime import UTC, datetime
from typing import Any

import structlog

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")

_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "password",
        "secret",
        "token",
        "api_key",
        "guest_name",
        "name",
        "email",
        "phone",
        "card_number",
        "raw_chat_text",
    }
)


def redact_text(value: str) -> str:
    """Redact emails, phone numbers, card numbers, and bearer tokens from text."""
    value = _BEARER_RE.sub("Bearer [REDACTED]", value)
    value = _EMAIL_RE.sub("[REDACTED_EMAIL]", value)
    value = _CARD_RE.sub("[REDACTED_CARD]", value)
    value = _PHONE_RE.sub("[REDACTED_PHONE]", value)
    return value


_PRESERVED_METADATA_KEYS = frozenset({"timestamp_utc", "trace_id", "span_id"})


def redact_mapping(data: Any, *, preserve_chat_text: bool = False) -> Any:
    """Recursively redact sensitive keys and PII patterns from structured payloads."""
    if isinstance(data, dict):
        result: dict[str, Any] = {}
        for key, value in data.items():
            lowered = str(key).lower()
            if lowered in _PRESERVED_METADATA_KEYS:
                result[key] = value
                continue
            if lowered == "raw_chat_text" and not preserve_chat_text and isinstance(value, str):
                result["token_count"] = len(value.split())
                result["intent_label"] = data.get("intent_label", "redacted")
                continue
            if lowered in _SENSITIVE_KEYS:
                result[key] = "[REDACTED]"
            else:
                result[key] = redact_mapping(value, preserve_chat_text=preserve_chat_text)
        return result
    if isinstance(data, list):
        return [redact_mapping(item, preserve_chat_text=preserve_chat_text) for item in data]
    if isinstance(data, str):
        return redact_text(data)
    return data


def _add_spec_fields(
    service_name: str,
) -> structlog.types.Processor:
    def processor(
        _logger: Any,
        method_name: str,
        event_dict: MutableMapping[str, Any],
    ) -> MutableMapping[str, Any]:
        event_dict.setdefault("timestamp_utc", datetime.now(UTC).isoformat())
        event_dict.setdefault("severity", method_name.upper())
        event_dict.setdefault("service_name", service_name)
        event_dict.setdefault("trace_id", None)
        event_dict.setdefault("span_id", None)
        event_dict.setdefault("session_id", None)
        event_dict.setdefault("table_id", None)
        event_dict.setdefault("event_type", event_dict.get("event", "APP_EVENT"))
        event_dict.setdefault("latency_ms", None)
        return event_dict

    return processor


def _redaction_processor(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    sanitized: dict[str, Any] = redact_mapping(dict(event_dict))
    event_dict.clear()
    event_dict.update(sanitized)
    return event_dict


def configure_logging(service_name: str = "smartbar-api", log_level: str = "INFO") -> None:
    """Configure structlog to emit spec-compliant JSON logs to stdout."""
    logging.basicConfig(
        level=getattr(logging, log_level.upper(), logging.INFO),
        format="%(message)s",
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            _add_spec_fields(service_name),
            _redaction_processor,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, log_level.upper(), logging.INFO)
        ),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )


def get_logger(name: str = "smartbar") -> structlog.typing.FilteringBoundLogger:
    """Return a structured logger bound with logger name."""
    logger: structlog.typing.FilteringBoundLogger = structlog.get_logger(name)
    return logger
