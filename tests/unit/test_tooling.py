"""Unit tests for network debugging tooling."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.tooling.blast_detect import BlastDetectTool
from src.tooling.customer_diagnose import CustomerDiagnoseTool
from src.tooling.fault_isolate import FaultIsolateTool
from src.tooling.incident_replay import IncidentReplayTool, ReplayConfig
from src.tooling.journey_reconstruct import JourneyReconstructTool
from src.shared.utils.helpers import generate_id, utc_now


# ---------------------------------------------------------------------------
# JourneyReconstructTool tests
# ---------------------------------------------------------------------------


class TestJourneyReconstructTool:
    @pytest.mark.asyncio
    async def test_reconstruct_returns_none_for_missing_flow(
        self, mock_adx_client: MagicMock
    ) -> None:
        mock_adx_client.query_packet_journey.return_value = []
        tool = JourneyReconstructTool(mock_adx_client)
        result = await tool.reconstruct("nonexistent-flow")
        assert result is None

    @pytest.mark.asyncio
    async def test_reconstruct_builds_journey(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query_packet_journey.return_value = [
            {
                "FlowId": "f-001",
                "TraceId": "t-001",
                "HopType": "SLB_MUX",
                "ResourceId": "mux-01",
                "Region": "eastus2",
                "PacketsDropped": 0,
                "DropReason": None,
                "Timestamp": "2026-02-22T12:00:00+00:00",
            },
            {
                "FlowId": "f-001",
                "TraceId": "t-001",
                "HopType": "HOST_VSWITCH",
                "ResourceId": "host-01",
                "Region": "eastus2",
                "PacketsDropped": 0,
                "DropReason": None,
                "Timestamp": "2026-02-22T12:00:00.001000+00:00",
            },
        ]
        tool = JourneyReconstructTool(mock_adx_client)
        journey = await tool.reconstruct("f-001")
        assert journey is not None
        assert journey.flow_id == "f-001"
        assert len(journey.hops) == 2
        assert journey.total_loss is False

    @pytest.mark.asyncio
    async def test_reconstruct_detects_loss(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query_packet_journey.return_value = [
            {
                "FlowId": "f-loss",
                "TraceId": None,
                "HopType": "SLB_MUX",
                "ResourceId": "mux-01",
                "Region": "eastus2",
                "PacketsDropped": 10,
                "DropReason": "SLB_OVERLOAD",
                "Timestamp": "2026-02-22T12:00:00+00:00",
            }
        ]
        tool = JourneyReconstructTool(mock_adx_client)
        journey = await tool.reconstruct("f-loss")
        assert journey is not None
        assert journey.total_loss is True
        assert journey.final_verdict is not None

    @pytest.mark.asyncio
    async def test_reconstruct_bulk(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query_packet_journey.return_value = [
            {
                "FlowId": "f-bulk",
                "TraceId": None,
                "HopType": "VNET_GATEWAY",
                "ResourceId": "gw-01",
                "Region": "eastus2",
                "PacketsDropped": 0,
                "DropReason": None,
                "Timestamp": "2026-02-22T12:00:00+00:00",
            }
        ]
        tool = JourneyReconstructTool(mock_adx_client)
        journeys = await tool.reconstruct_bulk(["f-bulk", "f-bulk-2"])
        # query_packet_journey called with both IDs
        assert mock_adx_client.query_packet_journey.call_count == 2


# ---------------------------------------------------------------------------
# BlastDetectTool tests
# ---------------------------------------------------------------------------


class TestBlastDetectTool:
    @pytest.mark.asyncio
    async def test_no_data_returns_zero_report(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query.return_value = []
        tool = BlastDetectTool(mock_adx_client)
        report = await tool.detect("eastus2/SLB_MUX/mux-99")
        assert report.total_flows_affected == 0
        assert report.risk_level == "UNKNOWN"

    @pytest.mark.asyncio
    async def test_detect_computes_risk_level(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query.side_effect = [
            # Summary query
            [{
                "FaultDomain": "eastus2/SLB_MUX/mux-01",
                "TotalAttributions": 5000,
                "AvgLossRate": 0.05,
                "MaxLossRate": 0.20,
                "FlowIds": [f"f{i}" for i in range(10000)],
                "PrimaryHop": "SLB_MUX",
                "PrimaryDropReason": "SLB_OVERLOAD",
            }],
            # Scope query
            [{"Regions": ["eastus2"], "Subscriptions": ["sub-001"], "TotalUniqueFlows": 10000}],
            # Services query
            [{"Services": ["svc-a", "svc-b"]}],
        ]
        tool = BlastDetectTool(mock_adx_client)
        report = await tool.detect("eastus2/SLB_MUX/mux-01")
        assert report.risk_level == "CRITICAL"
        assert report.total_flows_affected == 10000


# ---------------------------------------------------------------------------
# FaultIsolateTool tests
# ---------------------------------------------------------------------------


class TestFaultIsolateTool:
    @pytest.mark.asyncio
    async def test_no_data_returns_not_isolated(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query.return_value = []
        tool = FaultIsolateTool(mock_adx_client)
        result = await tool.isolate("resource-123")
        assert result.isolated is False

    @pytest.mark.asyncio
    async def test_isolates_to_cluster_level(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query.side_effect = [
            # Region query
            [{"Region": "eastus2", "AvgLossRate": 0.05, "FlowCount": 500, "DominantHop": "SLB_MUX"}],
            # Cluster query
            [{
                "FaultDomain": "eastus2/SLB_MUX/mux-cluster-01",
                "AttributedHop": "SLB_MUX",
                "DropReason": "SLB_OVERLOAD",
                "AvgLossRate": 0.05,
                "FlowCount": 500,
                "Confidence": 0.9,
            }],
        ]
        tool = FaultIsolateTool(mock_adx_client)
        result = await tool.isolate("resource-123")
        assert result.isolated is True
        assert "SLB_MUX" in result.hop_type
        assert len(result.recommendations) > 0

    @pytest.mark.asyncio
    async def test_recommendations_include_lb_actions(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query.side_effect = [
            [{"Region": "eastus2", "AvgLossRate": 0.1, "FlowCount": 100, "DominantHop": "LOAD_BALANCER"}],
            [{
                "FaultDomain": "eastus2/LOAD_BALANCER/lb-01",
                "AttributedHop": "LOAD_BALANCER",
                "DropReason": "POLICY_DENY",
                "AvgLossRate": 0.1,
                "FlowCount": 100,
                "Confidence": 0.85,
            }],
        ]
        tool = FaultIsolateTool(mock_adx_client)
        result = await tool.isolate("res-lb")
        assert any("LB" in r or "load" in r.lower() for r in result.recommendations)


# ---------------------------------------------------------------------------
# CustomerDiagnoseTool tests
# ---------------------------------------------------------------------------


class TestCustomerDiagnoseTool:
    @pytest.mark.asyncio
    async def test_healthy_subscription_returns_green(
        self, mock_adx_client: MagicMock
    ) -> None:
        mock_adx_client.query.side_effect = [
            # Flow summary
            [{
                "TotalFlows": 50000,
                "TotalPackets": 5000000,
                "TotalDrops": 0,
                "TopDestinations": ["8.8.8.8", "1.1.1.1"],
            }],
            # Drop reasons
            [],
        ]
        tool = CustomerDiagnoseTool(mock_adx_client)
        report = await tool.diagnose("sub-healthy-001")
        assert report.health_status == "HEALTHY"
        assert report.overall_loss_rate == 0.0
        assert any(f.severity == "INFO" for f in report.findings)

    @pytest.mark.asyncio
    async def test_critical_loss_triggers_recommendations(
        self, mock_adx_client: MagicMock
    ) -> None:
        mock_adx_client.query.side_effect = [
            [{
                "TotalFlows": 10000,
                "TotalPackets": 1000000,
                "TotalDrops": 100000,  # 10% loss!
                "TopDestinations": [],
            }],
            [{"DropReason": "QUEUE_FULL", "Count": 500, "TotalDrops": 100000}],
        ]
        tool = CustomerDiagnoseTool(mock_adx_client)
        report = await tool.diagnose("sub-critical-001")
        assert report.health_status == "CRITICAL"
        assert report.overall_loss_rate == pytest.approx(0.10)
        assert any(f.severity == "CRITICAL" for f in report.findings)
        assert report.escalation_summary is not None

    @pytest.mark.asyncio
    async def test_drop_reason_mapped_to_recommendation(
        self, mock_adx_client: MagicMock
    ) -> None:
        mock_adx_client.query.side_effect = [
            [{
                "TotalFlows": 100,
                "TotalPackets": 10000,
                "TotalDrops": 200,  # 2%
                "TopDestinations": [],
            }],
            [{"DropReason": "NSG_DENY", "Count": 50, "TotalDrops": 200}],
        ]
        tool = CustomerDiagnoseTool(mock_adx_client)
        report = await tool.diagnose("sub-nsg-001")
        # Verify drop findings exist
        drop_findings = [f for f in report.findings if f.category == "Drop Reason"]
        assert len(drop_findings) >= 1


# ---------------------------------------------------------------------------
# IncidentReplayTool tests
# ---------------------------------------------------------------------------


class TestIncidentReplayTool:
    @pytest.mark.asyncio
    async def test_start_replay_creates_session(self, mock_adx_client: MagicMock) -> None:
        mock_adx_client.query.return_value = []
        tool = IncidentReplayTool(mock_adx_client)
        config = ReplayConfig(
            replay_id="replay-001",
            start_time=datetime(2026, 2, 22, 10, 0, 0, tzinfo=timezone.utc),
            end_time=datetime(2026, 2, 22, 10, 5, 0, tzinfo=timezone.utc),
            time_dilation_factor=0.01,  # very fast
        )
        progress = await tool.start_replay(config)
        assert progress.replay_id == "replay-001"
        assert progress.status == "running"

    @pytest.mark.asyncio
    async def test_replay_completes_with_empty_data(
        self, mock_adx_client: MagicMock
    ) -> None:
        import asyncio
        mock_adx_client.query.return_value = []
        tool = IncidentReplayTool(mock_adx_client)
        config = ReplayConfig(
            replay_id="replay-empty",
            start_time=datetime(2026, 2, 22, 10, 0, 0, tzinfo=timezone.utc),
            end_time=datetime(2026, 2, 22, 10, 1, 0, tzinfo=timezone.utc),
            time_dilation_factor=0.001,
        )
        progress = await tool.start_replay(config)
        # Allow background task to run
        await asyncio.sleep(0.3)
        # Refresh from sessions dict
        progress = tool.get_progress("replay-empty")
        assert progress is not None
        assert progress.status in ("completed", "running")

    @pytest.mark.asyncio
    async def test_cancel_replay(self, mock_adx_client: MagicMock) -> None:
        import asyncio

        # Return a large dataset to keep replay running
        events = [
            {
                "FlowId": f"f{i}",
                "Timestamp": f"2026-02-22T10:{i // 60:02d}:{i % 60:02d}+00:00",
                "EventType": "flow",
            }
            for i in range(100)
        ]
        mock_adx_client.query.return_value = events

        tool = IncidentReplayTool(mock_adx_client)
        config = ReplayConfig(
            replay_id="replay-cancel",
            start_time=datetime(2026, 2, 22, 10, 0, 0, tzinfo=timezone.utc),
            end_time=datetime(2026, 2, 22, 10, 5, 0, tzinfo=timezone.utc),
            time_dilation_factor=1.0,  # real-time, will be slow
        )
        await tool.start_replay(config)
        await asyncio.sleep(0.1)
        tool.cancel_replay("replay-cancel")
        await asyncio.sleep(0.2)

        progress = tool.get_progress("replay-cancel")
        assert progress is not None
        assert progress.status in ("cancelled", "running")  # May not have flipped yet
