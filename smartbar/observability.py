"""OpenTelemetry tracing setup and spec-defined metrics registry."""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased

from smartbar.config import Settings

PROPAGATED_SPANS = (
    "guest_http_request",
    "llm_inference",
    "tool_execution",
    "guardrail_evaluation",
    "pos_webhook_call",
    "kds_ws_broadcast",
)


class MetricsRegistry:
    """Thread-safe in-memory store for all spec-defined Prometheus-style metrics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counters: dict[tuple[str, tuple[tuple[str, str], ...]], int] = defaultdict(int)
        self.histograms: dict[tuple[str, tuple[tuple[str, str], ...]], list[float]] = defaultdict(
            list
        )
        self.gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)

    def inc_counter(self, name: str, labels: dict[str, str] | None = None, amount: int = 1) -> None:
        key = (name, tuple(sorted((labels or {}).items())))
        with self._lock:
            self.counters[key] += amount

    def observe_histogram(
        self,
        name: str,
        value: float,
        labels: dict[str, str] | None = None,
    ) -> None:
        key = (name, tuple(sorted((labels or {}).items())))
        with self._lock:
            samples = self.histograms[key]
            samples.append(value)
            if len(samples) > 10_000:
                del samples[: len(samples) - 10_000]

    def set_gauge(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        key = (name, tuple(sorted((labels or {}).items())))
        with self._lock:
            self.gauges[key] = value

    def get_counter_total(self, name: str) -> int:
        with self._lock:
            return sum(
                val for (metric_name, _), val in self.counters.items() if metric_name == name
            )

    def percentile(self, name: str, q: float) -> float | None:
        with self._lock:
            values = [
                sample
                for (metric_name, _), samples in self.histograms.items()
                if metric_name == name
                for sample in samples
            ]
        if not values:
            return None
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, round((q / 100.0) * (len(ordered) - 1))))
        return round(ordered[idx], 2)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counters": {
                    f"{name}{dict(lbls)}": val for (name, lbls), val in self.counters.items()
                },
                "histograms": {
                    f"{name}{dict(lbls)}": {
                        "count": len(vals),
                        "avg": round(sum(vals) / len(vals), 2) if vals else 0.0,
                    }
                    for (name, lbls), vals in self.histograms.items()
                },
                "gauges": {f"{name}{dict(lbls)}": val for (name, lbls), val in self.gauges.items()},
            }

    def reset(self) -> None:
        with self._lock:
            self.counters.clear()
            self.histograms.clear()
            self.gauges.clear()


metrics = MetricsRegistry()


def configure_tracing(settings: Settings) -> None:
    """Initialize OpenTelemetry TracerProvider with optional OTLP gRPC export."""
    resource = Resource.create({"service.name": settings.service_name})
    sampler = TraceIdRatioBased(settings.otel_normal_sample_rate)
    provider = TracerProvider(resource=resource, sampler=sampler)
    if settings.otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(endpoint=settings.otlp_endpoint)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)


@contextmanager
def traced_span(
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[dict[str, float]]:
    """Create a traced span and report elapsed latency in milliseconds."""
    tracer = trace.get_tracer("smartbar")
    timing = {"latency_ms": 0.0}
    start = time.perf_counter()
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, value)
        try:
            yield timing
        finally:
            timing["latency_ms"] = round((time.perf_counter() - start) * 1000.0, 2)
            span.set_attribute("latency_ms", timing["latency_ms"])


def current_trace_ids() -> tuple[str | None, str | None]:
    """Return active hex trace_id and span_id if tracing is active."""
    ctx = trace.get_current_span().get_span_context()
    if not ctx or not ctx.is_valid:
        return None, None
    return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
