"""End-to-end pipeline integration tests.

These tests simulate a full pipeline run through the processing stack
using in-memory components (no Azure dependencies required).

They validate:
- Events flow from ingestion → transport → processing → storage query
- Loss attribution triggers correct blast radius detection
- Causal graph is correctly built from attribution events
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.processing.causal_graph.graph_builder import CausalGraphBuilder
from src.processing.flow_correlator.correlator import FlowCorrelator
from src.processing.loss_attributor.attributor import LRUHopCache, LossAttributor
from src.shared.models.telemetry import DropReason, HopType, LossAttributionEvent, Region
from src.tooling.blast_detect import BlastDetectTool
from src.tooling.fault_isolate import FaultIsolateTool
from src.tooling.journey_reconstruct import JourneyReconstructTool
from tests.conftest import make_network_flow, make_loss_attribution


class TestEndToEndPipeline:
    """Validates the processing chain: flow → attribution → causal graph."""

    @pytest.mark.asyncio
    async def test_full_attribution_pipeline(self) -> None:
        """Simulate: lossy flows → attribution → causal graph built."""
        # Setup
        hop_cache = LRUHopCache(max_size=1000)
        attributor = LossAttributor(hop_cache, loss_threshold_rate=0.001)
        causal_builder = CausalGraphBuilder()

        attributions: list[LossAttributionEvent] = []

        async def on_attribution(a: LossAttributionEvent) -> None:
            attributions.append(a)
            await causal_builder.process_attribution(a)

        attributor.on_attribution(on_attribution)

        # Generate a burst of lossy flows on the same fault domain
        flows = [
            make_network_flow(
                flow_id=f"e2e-flow-{i:04d}",
                src_ip=f"10.0.{i // 256}.{i % 256}",
                dst_ip="10.100.0.1",
                packets_sent=1000,
                packets_dropped=50,
                drop_reason=DropReason.SLB_OVERLOAD,
                hop_type=HopType.SLB_MUX,
                resource_id="slb-mux-cluster-01",
            )
            for i in range(20)
        ]

        for flow in flows:
            await attributor.process_flows([flow.model_dump()])

        # Verify attribution pipeline
        assert len(attributions) == 20
        assert all(a.loss_rate == pytest.approx(0.05) for a in attributions)

        # Verify causal graph was built
        graph = await causal_builder.get_graph("eastus2")
        assert graph is not None
        assert len(graph.nodes) >= 2
        assert graph.root_cause_node_id is not None

        # Verify blast radius
        final_attr = attributions[-1]
        assert final_attr.affected_flows == 20

    @pytest.mark.asyncio
    async def test_correlation_then_attribution(self) -> None:
        """Simulate: spans correlated → correlated flows sent to attributor."""
        correlator = FlowCorrelator(window_seconds=0.05, eviction_interval_seconds=0.05)
        hop_cache = LRUHopCache(max_size=1000)
        attributor = LossAttributor(hop_cache, loss_threshold_rate=0.001)

        correlations = []
        attributions = []

        async def on_correlation(c: Any) -> None:
            correlations.append(c)

        async def on_attribution(a: LossAttributionEvent) -> None:
            attributions.append(a)

        correlator.on_correlation(on_correlation)
        attributor.on_attribution(on_attribution)

        await correlator.start()

        # Inject correlated spans with network loss
        spans = [
            {
                "trace_id": "e2e-trace-001",
                "attributes": {
                    "service.name": "frontend",
                    "network.flow_id": "e2e-flow-001",
                    "network.packets_dropped": 10,
                    "cloud.region": "eastus2",
                },
            },
            {
                "trace_id": "e2e-trace-001",
                "attributes": {
                    "service.name": "backend",
                    "network.flow_id": "e2e-flow-001",
                    "cloud.region": "eastus2",
                },
            },
        ]

        await correlator.process_spans(spans)
        await asyncio.sleep(0.3)  # Wait for eviction
        await correlator.stop()

        assert len(correlations) >= 1
        assert correlations[-1].trace_id == "e2e-trace-001"
        assert correlations[-1].has_loss is True

    @pytest.mark.asyncio
    async def test_zero_loss_flows_not_attributed(self) -> None:
        """Healthy traffic should never produce attribution events."""
        hop_cache = LRUHopCache(max_size=1000)
        attributor = LossAttributor(hop_cache, loss_threshold_rate=0.001)
        attributions: list[Any] = []

        async def capture(a: Any) -> None:
            attributions.append(a)

        attributor.on_attribution(capture)

        healthy_flows = [
            make_network_flow(packets_sent=10000, packets_dropped=0)
            for _ in range(50)
        ]
        for flow in healthy_flows:
            await attributor.process_flows([flow.model_dump()])

        assert len(attributions) == 0

    @pytest.mark.asyncio
    async def test_mixed_healthy_and_lossy_flows(self) -> None:
        """Only lossy flows above threshold should be attributed."""
        hop_cache = LRUHopCache(max_size=1000)
        attributor = LossAttributor(hop_cache, loss_threshold_rate=0.01)
        attributions: list[LossAttributionEvent] = []

        async def capture(a: LossAttributionEvent) -> None:
            attributions.append(a)

        attributor.on_attribution(capture)

        # 50 healthy, 10 lossy (10% drop rate - above 1% threshold)
        events = []
        for i in range(50):
            events.append(make_network_flow(packets_sent=1000, packets_dropped=0).model_dump())
        for i in range(10):
            events.append(
                make_network_flow(
                    flow_id=f"lossy-{i:03d}",
                    packets_sent=1000,
                    packets_dropped=100,
                    drop_reason=DropReason.QUEUE_FULL,
                    hop_type=HopType.HOST_VSWITCH,
                ).model_dump()
            )

        await attributor.process_flows(events)
        assert len(attributions) == 10


class TestThroughputBaseline:
    """Validate processing performance meets minimum throughput requirements.

    These are smoke-level benchmarks to catch catastrophic regressions.
    Full load testing is done with k6/Locust separately.
    """

    @pytest.mark.asyncio
    async def test_attributor_processes_10k_events_under_5s(self) -> None:
        """10,000 flow events should be processed in < 5 seconds."""
        import time

        hop_cache = LRUHopCache(max_size=100_000)
        attributor = LossAttributor(hop_cache, loss_threshold_rate=0.001)

        events = [
            make_network_flow(
                flow_id=f"perf-{i:06d}",
                packets_sent=1000,
                packets_dropped=5 if i % 3 == 0 else 0,
                drop_reason=DropReason.QUEUE_FULL if i % 3 == 0 else None,
                hop_type=HopType.HOST_VSWITCH if i % 3 == 0 else None,
            ).model_dump()
            for i in range(10_000)
        ]

        start = time.monotonic()
        await attributor.process_flows(events)
        elapsed = time.monotonic() - start

        assert elapsed < 5.0, f"Processing 10k events took {elapsed:.2f}s > 5s"

    @pytest.mark.asyncio
    async def test_hop_cache_100k_puts_under_3s(self) -> None:
        """LRU cache should handle 100k insertions in < 3 seconds."""
        import time

        cache = LRUHopCache(max_size=200_000)
        records = [
            (
                f"key-{i:06d}",
                HopRecord(
                    device_id=f"dev-{i}",
                    hop_type=HopType.SLB_MUX,
                    region="eastus2",
                    loss_count=0,
                    total_count=100,
                ),
            )
            for i in range(100_000)
        ]

        from src.processing.loss_attributor.attributor import HopRecord

        start = time.monotonic()
        for key, record in records:
            await cache.put(key, record)
        elapsed = time.monotonic() - start

        assert elapsed < 3.0, f"100k cache puts took {elapsed:.2f}s > 3s"
