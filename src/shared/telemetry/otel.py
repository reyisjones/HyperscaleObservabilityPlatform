"""OpenTelemetry SDK bootstrap for platform services."""

from __future__ import annotations

import os
from typing import Optional

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

import structlog

log = structlog.get_logger(__name__)

_tracer_provider: Optional[TracerProvider] = None
_meter_provider: Optional[MeterProvider] = None


def configure_telemetry(
    service_name: str,
    service_version: str = "1.0.0",
    environment: str = "dev",
    region: str = "unknown",
    otlp_endpoint: Optional[str] = None,
) -> None:
    """Bootstrap OTEL SDK for a platform service.

    Configures both tracing and metrics with OTLP export.
    Falls back to no-op if endpoint is not configured (local dev).
    """
    global _tracer_provider, _meter_provider

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": service_version,
            "deployment.environment": environment,
            "cloud.region": region,
            "cloud.provider": "azure",
        }
    )

    endpoint = otlp_endpoint or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")

    # --- Tracing ---
    tp = TracerProvider(resource=resource)
    if endpoint:
        exporter = OTLPSpanExporter(endpoint=endpoint, insecure=not endpoint.startswith("https"))
        tp.add_span_processor(BatchSpanProcessor(exporter))
        log.info("otel_trace_exporter_configured", endpoint=endpoint)
    else:
        log.warning("otel_trace_no_exporter", note="Running without trace export")

    trace.set_tracer_provider(tp)
    _tracer_provider = tp

    # --- Metrics ---
    readers = []
    if endpoint:
        metric_exporter = OTLPMetricExporter(
            endpoint=endpoint, insecure=not endpoint.startswith("https")
        )
        readers.append(PeriodicExportingMetricReader(metric_exporter, export_interval_millis=15_000))

    mp = MeterProvider(resource=resource, metric_readers=readers)
    metrics.set_meter_provider(mp)
    _meter_provider = mp

    log.info(
        "otel_sdk_configured",
        service=service_name,
        environment=environment,
        region=region,
    )


def get_tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)


def get_meter(name: str) -> metrics.Meter:
    return metrics.get_meter(name)


def shutdown_telemetry() -> None:
    """Flush and shutdown SDK providers."""
    if _tracer_provider:
        _tracer_provider.shutdown()
    if _meter_provider:
        _meter_provider.shutdown()
    log.info("otel_sdk_shutdown")
