"""Configuration loader for the Hyperscale Observability Platform.

Layers (last wins):
  1. base.yaml
  2. {ENVIRONMENT}.yaml
  3. Environment variables (prefixed OBS_)
  4. Azure Key Vault references (resolved at startup)
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class EventHubsConfig(BaseModel):
    namespace: str
    traces_hub: str = "traces-raw"
    metrics_hub: str = "metrics-raw"
    logs_hub: str = "logs-raw"
    flows_hub: str = "network-flows"
    control_hub: str = "control-signals"
    consumer_group: str = "processing-cg"
    checkpoint_store_conn: str = ""
    max_batch_size: int = Field(default=1000, ge=1)
    prefetch_count: int = Field(default=300, ge=1)


class ADXConfig(BaseModel):
    cluster_uri: str
    database: str = "observability"
    traces_table: str = "Traces"
    metrics_table: str = "Metrics"
    logs_table: str = "Logs"
    flows_table: str = "NetworkFlows"
    loss_table: str = "LossAttributions"
    causal_graph_table: str = "CausalGraphs"
    ingestion_uri: str = ""
    managed_identity_client_id: str = ""


class StorageConfig(BaseModel):
    account_name: str
    warm_container: str = "warm-telemetry"
    cold_container: str = "cold-telemetry"
    parquet_row_group_size: int = Field(default=50_000, ge=1000)


class RedisConfig(BaseModel):
    host: str = "localhost"
    port: int = Field(default=6379, ge=1, le=65535)
    db: int = Field(default=0, ge=0)
    ssl: bool = True
    hop_cache_ttl_seconds: int = Field(default=300, ge=10)


class SamplingConfig(BaseModel):
    head_sample_rate: float = Field(default=0.10, ge=0.0, le=1.0)
    always_sample_on_loss: bool = True
    always_sample_on_error: bool = True
    adaptive_target_rate: float = Field(default=0.10, ge=0.0, le=1.0)
    emergency_rate_limit: int = Field(default=500_000, description="Max events/sec at gateway")


class ProcessingConfig(BaseModel):
    flow_correlation_window_seconds: int = Field(default=5, ge=1)
    loss_threshold_rate: float = Field(default=0.001, ge=0, le=1)
    hop_cache_size: int = Field(default=1_000_000, ge=1000)
    causal_graph_max_nodes: int = Field(default=10_000, ge=10)
    worker_threads: int = Field(default=8, ge=1)


class OTLPConfig(BaseModel):
    grpc_endpoint: str = "0.0.0.0:4317"
    http_endpoint: str = "0.0.0.0:4318"
    tls_enabled: bool = True


class ObservabilityConfig(BaseModel):
    """Platform self-telemetry configuration."""

    prometheus_port: int = Field(default=9090, ge=1, le=65535)
    log_level: str = "INFO"
    log_format: str = "json"
    trace_exporter_endpoint: str = ""
    service_name: str = "obs-platform"
    environment: str = "dev"


class PlatformConfig(BaseModel):
    """Root configuration object."""

    region: str = "eastus2"
    environment: str = "dev"
    event_hubs: EventHubsConfig
    adx: ADXConfig
    storage: StorageConfig
    redis: RedisConfig
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    processing: ProcessingConfig = Field(default_factory=ProcessingConfig)
    otlp: OTLPConfig = Field(default_factory=OTLPConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)

    @field_validator("region")
    @classmethod
    def region_lowercase(cls, v: str) -> str:
        return v.lower()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge two dicts; override takes priority."""
    result = dict(base)
    for key, val in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(val, dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = val
    return result


def _env_overrides(prefix: str = "OBS_") -> dict[str, Any]:
    """Build nested dict from OBS__SECTION__KEY=value env vars."""
    overrides: dict[str, Any] = {}
    for key, val in os.environ.items():
        if not key.startswith(prefix):
            continue
        parts = key[len(prefix):].lower().split("__")
        node = overrides
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = val
    return overrides


@lru_cache(maxsize=1)
def load_config(config_dir: Optional[str] = None) -> PlatformConfig:
    """Load and merge layered configuration."""
    base_dir = Path(config_dir) if config_dir else Path(__file__).parents[3] / "config"
    environment = os.getenv("ENVIRONMENT", "dev").lower()

    merged: dict[str, Any] = {}

    base_path = base_dir / "base.yaml"
    if base_path.exists():
        with open(base_path) as f:
            merged = yaml.safe_load(f) or {}

    env_path = base_dir / f"{environment}.yaml"
    if env_path.exists():
        with open(env_path) as f:
            env_data = yaml.safe_load(f) or {}
        merged = _deep_merge(merged, env_data)

    # Apply env variable overrides
    merged = _deep_merge(merged, _env_overrides())
    merged["environment"] = environment

    return PlatformConfig(**merged)


def reload_config() -> PlatformConfig:
    """Force reload (clears LRU cache)."""
    load_config.cache_clear()
    return load_config()
