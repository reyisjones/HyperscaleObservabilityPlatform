"""Flow correlation service.

Joins OpenTelemetry spans by trace_id within a sliding time window
and correlates them with network flow events to reconstruct the
end-to-end path of a distributed transaction.

Design:
- Receives events from Event Hubs `traces-raw` topic
- Groups spans by trace_id using a TTL-bounded window (default 5s)
- Emits correlated FlowCorrelation objects to `network-flows` topic
- Stateless across restarts (idempotent by trace_id + time window)
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

import structlog
from opentelemetry import metrics, trace

from src.shared.models.telemetry import NetworkFlow
from src.shared.utils.helpers import utc_now

log = structlog.get_logger(__name__)
_tracer = trace.get_tracer(__name__)
_meter = metrics.get_meter(__name__)

_correlations_emitted = _meter.create_counter(
    "obs.processing.correlations_emitted",
    unit="correlations",
)
_window_size_hist = _meter.create_histogram(
    "obs.processing.correlation_window_size",
    unit="spans",
)
_evictions = _meter.create_counter(
    "obs.processing.window_evictions",
    unit="windows",
)


@dataclass
class SpanWindow:
    """Accumulates spans for a single trace_id within a time window."""

    trace_id: str
    spans: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.monotonic)
    last_updated: float = field(default_factory=time.monotonic)

    def add(self, span: dict[str, Any]) -> None:
        self.spans.append(span)
        self.last_updated = time.monotonic()

    def is_expired(self, window_seconds: float) -> bool:
        return (time.monotonic() - self.created_at) > window_seconds


@dataclass
class FlowCorrelation:
    """Result of correlating spans for a single trace."""

    trace_id: str
    span_count: int
    correlated_flows: list[str]  # flow_ids
    service_names: list[str]
    total_duration_ms: float
    has_errors: bool
    has_loss: bool
    regions: list[str]
    timestamp: str  # ISO-8601


class FlowCorrelator:
    """Correlates OpenTelemetry spans into flow-level aggregates.

    Thread-safety: designed for single-threaded asyncio execution.
    """

    def __init__(
        self,
        window_seconds: float = 5.0,
        max_windows: int = 500_000,
        eviction_interval_seconds: float = 1.0,
    ) -> None:
        self._window_seconds = window_seconds
        self._max_windows = max_windows
        self._eviction_interval = eviction_interval_seconds
        self._windows: dict[str, SpanWindow] = {}
        self._eviction_task: Optional[asyncio.Task[None]] = None
        self._emit_callbacks: list[Any] = []

    def on_correlation(self, callback: Any) -> None:
        """Register a callback for emitted correlations."""
        self._emit_callbacks.append(callback)

    async def start(self) -> None:
        self._eviction_task = asyncio.create_task(self._eviction_loop())
        log.info("flow_correlator_started", window_seconds=self._window_seconds)

    async def stop(self) -> None:
        if self._eviction_task:
            self._eviction_task.cancel()
            try:
                await self._eviction_task
            except asyncio.CancelledError:
                pass

    async def process_spans(self, events: list[dict[str, Any]]) -> None:
        """Ingest a batch of OTEL span events."""
        with _tracer.start_as_current_span("process_spans"):
            for event in events:
                trace_id = event.get("trace_id") or event.get("traceId", "")
                if not trace_id:
                    continue

                if len(self._windows) >= self._max_windows:
                    # Backpressure: drop low-priority (no error, no loss)
                    if not event.get("status", {}).get("code") == "ERROR":
                        log.warning("correlator_backpressure_drop", trace_id=trace_id)
                        continue

                if trace_id not in self._windows:
                    self._windows[trace_id] = SpanWindow(trace_id=trace_id)

                self._windows[trace_id].add(event)

    async def _eviction_loop(self) -> None:
        """Periodically flush expired windows and emit correlations."""
        while True:
            try:
                await asyncio.sleep(self._eviction_interval)
                expired = [
                    tid
                    for tid, win in self._windows.items()
                    if win.is_expired(self._window_seconds)
                ]
                for trace_id in expired:
                    window = self._windows.pop(trace_id)
                    correlation = self._build_correlation(window)
                    _window_size_hist.record(len(window.spans))
                    _correlations_emitted.add(1)
                    _evictions.add(1)
                    await self._emit(correlation)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.error("eviction_loop_error", error=str(exc))

    def _build_correlation(self, window: SpanWindow) -> FlowCorrelation:
        spans = window.spans
        flow_ids: list[str] = []
        service_names: list[str] = []
        regions: list[str] = []
        has_errors = False
        has_loss = False
        durations: list[float] = []

        for span in spans:
            attrs = span.get("attributes", {}) or span.get("resource", {})
            fid = attrs.get("network.flow_id") or attrs.get("flow_id")
            if fid:
                flow_ids.append(fid)
            svc = attrs.get("service.name")
            if svc and svc not in service_names:
                service_names.append(svc)
            region = attrs.get("cloud.region")
            if region and region not in regions:
                regions.append(region)
            if span.get("status", {}).get("code") == "ERROR":
                has_errors = True
            if attrs.get("network.packets_dropped", 0) > 0:
                has_loss = True
            dur = span.get("durationMs") or span.get("duration_ms")
            if dur is not None:
                durations.append(float(dur))

        return FlowCorrelation(
            trace_id=window.trace_id,
            span_count=len(spans),
            correlated_flows=list(set(flow_ids)),
            service_names=service_names,
            total_duration_ms=max(durations) if durations else 0.0,
            has_errors=has_errors,
            has_loss=has_loss,
            regions=regions,
            timestamp=utc_now().isoformat(),
        )

    async def _emit(self, correlation: FlowCorrelation) -> None:
        for cb in self._emit_callbacks:
            try:
                await cb(correlation)
            except Exception as exc:
                log.error("emit_callback_error", error=str(exc))
