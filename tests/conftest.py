"""Test configuration and shared fixtures."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.shared.models.telemetry import (
    DropReason,
    HopType,
    LossAttributionEvent,
    NetworkFlow,
    Protocol,
    Region,
)
from src.shared.utils.helpers import generate_id, utc_now


# ---------------------------------------------------------------------------
# Common model factories
# ---------------------------------------------------------------------------


def make_network_flow(
    flow_id: str | None = None,
    src_ip: str = "10.0.0.1",
    dst_ip: str = "10.0.0.2",
    src_port: int = 12345,
    dst_port: int = 443,
    protocol: Protocol = Protocol.TCP,
    packets_sent: int = 1000,
    packets_dropped: int = 0,
    drop_reason: DropReason | None = None,
    hop_type: HopType | None = None,
    region: Region = Region.EAST_US_2,
    resource_id: str | None = None,
) -> NetworkFlow:
    return NetworkFlow(
        flow_id=flow_id or generate_id("flow-"),
        timestamp=utc_now(),
        region=region,
        src_ip=src_ip,
        dst_ip=dst_ip,
        src_port=src_port,
        dst_port=dst_port,
        protocol=protocol,
        bytes_sent=packets_sent * 1400,
        packets_sent=packets_sent,
        packets_dropped=packets_dropped,
        drop_reason=drop_reason,
        hop_type=hop_type,
        resource_id=resource_id or generate_id("res-"),
    )


def make_loss_attribution(
    flow_id: str | None = None,
    fault_domain: str = "eastus2/SLB_MUX/mux-01",
    loss_rate: float = 0.05,
    confidence: float = 0.9,
    hop_type: HopType = HopType.SLB_MUX,
) -> LossAttributionEvent:
    return LossAttributionEvent(
        attribution_id=generate_id("attr-"),
        flow_id=flow_id or generate_id("flow-"),
        timestamp=utc_now(),
        region=Region.EAST_US_2,
        fault_domain=fault_domain,
        attributed_hop=hop_type,
        drop_reason=DropReason.SLB_OVERLOAD,
        loss_rate=loss_rate,
        affected_flows=1,
        confidence=confidence,
    )


@pytest.fixture
def sample_flow() -> NetworkFlow:
    return make_network_flow()


@pytest.fixture
def lossy_flow() -> NetworkFlow:
    return make_network_flow(
        packets_sent=1000,
        packets_dropped=50,
        drop_reason=DropReason.SLB_OVERLOAD,
        hop_type=HopType.SLB_MUX,
    )


@pytest.fixture
def sample_attribution() -> LossAttributionEvent:
    return make_loss_attribution()


@pytest.fixture
def mock_adx_client() -> MagicMock:
    """Mock ADX client that returns empty results by default."""
    client = MagicMock()
    client.query = AsyncMock(return_value=[])
    client.query_traces = AsyncMock(return_value=[])
    client.query_flows = AsyncMock(return_value=[])
    client.query_loss_attributions = AsyncMock(return_value=[])
    client.query_slo = AsyncMock(return_value=[])
    client.query_packet_journey = AsyncMock(return_value=[])
    return client


@pytest.fixture(scope="session")
def event_loop_policy():
    return asyncio.DefaultEventLoopPolicy()
