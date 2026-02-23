"""Unit tests for the query API layer."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient
from httpx._transports.asgi import ASGITransport

from src.query.api.main import app
from tests.conftest import make_network_flow


@pytest.fixture
def mock_adx() -> MagicMock:
    client = MagicMock()
    client.query = AsyncMock(return_value=[])
    client.query_traces = AsyncMock(return_value=[])
    client.query_flows = AsyncMock(return_value=[])
    client.query_loss_attributions = AsyncMock(return_value=[])
    client.query_slo = AsyncMock(return_value=[])
    client.query_packet_journey = AsyncMock(return_value=[])
    client.connect = MagicMock()
    client.close = MagicMock()
    return client


@pytest.fixture
def api_client(mock_adx: MagicMock) -> TestClient:
    """Create a synchronous test client with mocked ADX."""
    app.state.adx = mock_adx
    return TestClient(app, raise_server_exceptions=True)


class TestHealthEndpoints:
    def test_healthz_returns_200(self, api_client: TestClient) -> None:
        response = api_client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "healthy"}

    def test_docs_available(self, api_client: TestClient) -> None:
        response = api_client.get("/docs")
        assert response.status_code == 200


class TestTracesRouter:
    def test_get_trace_not_found(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_traces.return_value = []
        response = api_client.get("/v1/traces/nonexistent-trace")
        assert response.status_code == 404

    def test_get_trace_found(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_traces.return_value = [
            {"TraceId": "abc123", "ServiceName": "svc-a", "DurationMs": 10.5}
        ]
        response = api_client.get("/v1/traces/abc123")
        assert response.status_code == 200
        data = response.json()
        assert data["trace_id"] == "abc123"
        assert data["span_count"] == 1

    def test_query_traces_returns_list(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_traces.return_value = [
            {"TraceId": f"t{i}", "ServiceName": "svc"} for i in range(5)
        ]
        response = api_client.get("/v1/traces/")
        assert response.status_code == 200
        data = response.json()
        assert data["count"] == 5


class TestFlowsRouter:
    def test_query_flows_empty(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_flows.return_value = []
        response = api_client.get("/v1/flows/")
        assert response.status_code == 200
        data = response.json()
        assert data["flows"] == []
        assert data["count"] == 0

    def test_query_flows_with_filters(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_flows.return_value = [{"FlowId": "f1"}]
        response = api_client.get("/v1/flows/?src=10.0.0.1&dst=10.0.0.2&window=10")
        assert response.status_code == 200
        mock_adx.query_flows.assert_called_once_with(
            src_ip="10.0.0.1", dst_ip="10.0.0.2", window_minutes=10, limit=1000
        )

    def test_packet_journey_not_found(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_packet_journey.return_value = []
        response = api_client.get("/v1/flows/packet-journey/missing-flow")
        assert response.status_code == 404

    def test_packet_journey_found(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_packet_journey.return_value = [
            {
                "FlowId": "f-001",
                "HopType": "SLB_MUX",
                "PacketsDropped": 0,
                "Timestamp": "2026-02-22T12:00:00Z",
            }
        ]
        response = api_client.get("/v1/flows/packet-journey/f-001")
        assert response.status_code == 200
        data = response.json()
        assert data["flow_id"] == "f-001"
        assert data["hop_count"] == 1
        assert data["has_loss"] is False


class TestLossRouter:
    def test_query_loss_empty(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_loss_attributions.return_value = []
        response = api_client.get("/v1/loss-attribution/")
        assert response.status_code == 200
        data = response.json()
        assert data["count"] == 0

    def test_blast_radius_query(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query.return_value = [
            {
                "FaultDomain": "eastus2/SLB_MUX/mux-01",
                "TotalFlows": 500,
                "AvgLossRate": 0.05,
            }
        ]
        response = api_client.get(
            "/v1/loss-attribution/blast-radius?fault_domain=eastus2/SLB_MUX/mux-01"
        )
        assert response.status_code == 200


class TestSLORouter:
    def test_slo_healthy(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_slo.return_value = [
            {
                "RequestCount": 10000,
                "ErrorCount": 0,
                "P99LatencyMs": 45.0,
                "AvailabilityRate": 1.0,
            }
        ]
        response = api_client.get("/v1/slo/?service=my-service")
        assert response.status_code == 200
        data = response.json()
        assert data["slo_met"] is True
        assert data["breach_risk"] == "LOW"

    def test_slo_breached(self, api_client: TestClient, mock_adx: MagicMock) -> None:
        mock_adx.query_slo.return_value = [
            {
                "RequestCount": 10000,
                "ErrorCount": 100,
                "P99LatencyMs": 500.0,
                "AvailabilityRate": 0.99,
            }
        ]
        response = api_client.get("/v1/slo/?service=degraded-service")
        assert response.status_code == 200
        data = response.json()
        assert data["slo_met"] is False
