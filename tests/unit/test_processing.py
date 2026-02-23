"""Unit tests for the processing layer (correlator, attributor, graph builder)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest

from src.processing.causal_graph.graph_builder import CausalGraphBuilder
from src.processing.flow_correlator.correlator import FlowCorrelator, SpanWindow
from src.processing.loss_attributor.attributor import LRUHopCache, LossAttributor, HopRecord
from src.shared.models.telemetry import (
    DropReason,
    HopType,
    LossAttributionEvent,
    Protocol,
    Region,
)
from tests.conftest import make_loss_attribution, make_network_flow


# ---------------------------------------------------------------------------
# FlowCorrelator tests
# ---------------------------------------------------------------------------


class TestFlowCorrelator:
    @pytest.mark.asyncio
    async def test_span_window_accumulates_spans(self) -> None:
        correlator = FlowCorrelator(window_seconds=1.0)
        await correlator.start()

        spans = [
            {"trace_id": "trace-001", "attributes": {"service.name": "svc-a"}},
            {"trace_id": "trace-001", "attributes": {"service.name": "svc-b"}},
        ]

        await correlator.process_spans(spans)
        assert "trace-001" in correlator._windows
        assert len(correlator._windows["trace-001"].spans) == 2
        await correlator.stop()

    @pytest.mark.asyncio
    async def test_spans_without_trace_id_skipped(self) -> None:
        correlator = FlowCorrelator(window_seconds=5.0)
        await correlator.start()

        spans = [
            {"spanId": "span-1", "attributes": {}},  # no trace_id
            {"trace_id": "", "attributes": {}},       # empty trace_id
        ]
        await correlator.process_spans(spans)
        assert len(correlator._windows) == 0
        await correlator.stop()

    @pytest.mark.asyncio
    async def test_expired_windows_emit_correlations(self) -> None:
        emitted = []
        correlator = FlowCorrelator(window_seconds=0.05, eviction_interval_seconds=0.05)
        correlator.on_correlation(lambda c: emitted.append(c) or asyncio.coroutine(lambda: None)())

        # Patch: use direct async callback
        async def capture(c: Any) -> None:
            emitted.append(c)

        correlator._emit_callbacks = [capture]
        await correlator.start()

        spans = [{"trace_id": "trace-expire", "attributes": {"service.name": "svc-x"}}]
        await correlator.process_spans(spans)

        # Wait for eviction
        await asyncio.sleep(0.2)
        await correlator.stop()

        assert len(emitted) >= 1
        assert emitted[0].trace_id == "trace-expire"

    @pytest.mark.asyncio
    async def test_correlation_detects_loss(self) -> None:
        correlator = FlowCorrelator(window_seconds=0.05, eviction_interval_seconds=0.05)
        emitted = []

        async def capture(c: Any) -> None:
            emitted.append(c)

        correlator._emit_callbacks = [capture]
        await correlator.start()

        spans = [
            {
                "trace_id": "trace-loss",
                "attributes": {
                    "service.name": "svc-c",
                    "network.packets_dropped": 10,
                },
            }
        ]
        await correlator.process_spans(spans)
        await asyncio.sleep(0.2)
        await correlator.stop()

        assert any(c.has_loss for c in emitted)

    def test_span_window_expiry(self) -> None:
        import time
        window = SpanWindow(trace_id="t1")
        assert not window.is_expired(10.0)
        # Simulate age
        window.created_at = time.monotonic() - 15
        assert window.is_expired(10.0)


# ---------------------------------------------------------------------------
# LRUHopCache tests
# ---------------------------------------------------------------------------


class TestLRUHopCache:
    @pytest.mark.asyncio
    async def test_put_and_get(self) -> None:
        cache = LRUHopCache(max_size=10)
        record = HopRecord(
            device_id="dev-1",
            hop_type=HopType.SLB_MUX,
            region="eastus2",
            loss_count=5,
            total_count=100,
        )
        await cache.put("key1", record)
        result = await cache.get("key1")
        assert result is not None
        assert result.device_id == "dev-1"

    @pytest.mark.asyncio
    async def test_missing_key_returns_none(self) -> None:
        cache = LRUHopCache(max_size=10)
        result = await cache.get("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_evicts_oldest_when_full(self) -> None:
        cache = LRUHopCache(max_size=3)
        for i in range(4):
            rec = HopRecord(
                device_id=f"dev-{i}",
                hop_type=HopType.HOST_VSWITCH,
                region="eastus2",
                loss_count=0,
                total_count=100,
            )
            await cache.put(f"key{i}", rec)

        # key0 should be evicted (oldest)
        result = await cache.get("key0")
        assert result is None

    @pytest.mark.asyncio
    async def test_batch_get(self) -> None:
        cache = LRUHopCache(max_size=100)
        for i in range(5):
            rec = HopRecord(
                device_id=f"dev-{i}",
                hop_type=HopType.VNET_GATEWAY,
                region="eastus2",
                loss_count=1,
                total_count=100,
            )
            await cache.put(f"k{i}", rec)

        results = await cache.get_batch(["k0", "k2", "k4", "k99"])
        assert len(results) == 3
        assert "k99" not in results

    def test_hop_record_loss_rate(self) -> None:
        rec = HopRecord(
            device_id="d", hop_type=HopType.SLB_MUX, region="r",
            loss_count=10, total_count=200
        )
        assert rec.loss_rate == pytest.approx(0.05)

    def test_hop_record_zero_total(self) -> None:
        rec = HopRecord(
            device_id="d", hop_type=HopType.SLB_MUX, region="r",
            loss_count=0, total_count=0
        )
        assert rec.loss_rate == 0.0


# ---------------------------------------------------------------------------
# LossAttributor tests
# ---------------------------------------------------------------------------


class TestLossAttributor:
    @pytest.mark.asyncio
    async def test_healthy_flow_not_attributed(self) -> None:
        """Flows with zero drops should not produce attributions."""
        cache = LRUHopCache(max_size=100)
        attributor = LossAttributor(cache, loss_threshold_rate=0.001)
        emitted = []

        async def capture(a: Any) -> None:
            emitted.append(a)

        attributor.on_attribution(capture)

        flow = make_network_flow(packets_sent=1000, packets_dropped=0)
        await attributor.process_flows([flow.model_dump()])
        assert len(emitted) == 0

    @pytest.mark.asyncio
    async def test_lossy_flow_produces_attribution(self) -> None:
        """Flows with drops above threshold generate attribution events."""
        cache = LRUHopCache(max_size=100)
        attributor = LossAttributor(cache, loss_threshold_rate=0.001)
        emitted = []

        async def capture(a: LossAttributionEvent) -> None:
            emitted.append(a)

        attributor.on_attribution(capture)

        flow = make_network_flow(
            packets_sent=1000,
            packets_dropped=50,
            drop_reason=DropReason.SLB_OVERLOAD,
            hop_type=HopType.SLB_MUX,
        )
        await attributor.process_flows([flow.model_dump()])
        assert len(emitted) == 1
        assert emitted[0].loss_rate == pytest.approx(0.05)

    @pytest.mark.asyncio
    async def test_attribution_confidence_with_cache_hit(self) -> None:
        """Cache hits increase attribution confidence."""
        cache = LRUHopCache(max_size=100)
        flow = make_network_flow(
            packets_sent=1000,
            packets_dropped=100,
            drop_reason=DropReason.QUEUE_FULL,
            hop_type=HopType.HOST_VSWITCH,
        )

        # Pre-populate cache with matching hop record
        record = HopRecord(
            device_id=flow.resource_id or "unknown",
            hop_type=HopType.HOST_VSWITCH,
            region=flow.region.value,
            loss_count=100,
            total_count=1000,
        )
        await cache.put(f"{flow.resource_id}:{flow.flow_id}", record)

        attributor = LossAttributor(cache, loss_threshold_rate=0.001)
        emitted = []

        async def capture(a: LossAttributionEvent) -> None:
            emitted.append(a)

        attributor.on_attribution(capture)
        await attributor.process_flows([flow.model_dump()])

        assert len(emitted) == 1
        assert emitted[0].confidence > 0.3

    @pytest.mark.asyncio
    async def test_blast_radius_accumulates(self) -> None:
        """Multiple flows with same fault domain increases blast radius."""
        cache = LRUHopCache(max_size=100)
        attributor = LossAttributor(cache, loss_threshold_rate=0.001)
        emitted = []

        async def capture(a: LossAttributionEvent) -> None:
            emitted.append(a)

        attributor.on_attribution(capture)

        for i in range(5):
            flow = make_network_flow(
                flow_id=f"flow-{i:03d}",
                packets_sent=1000,
                packets_dropped=10,
                drop_reason=DropReason.SLB_OVERLOAD,
                hop_type=HopType.SLB_MUX,
                resource_id="mux-01",  # same resource → same fault domain
            )
            await attributor.process_flows([flow.model_dump()])

        assert len(emitted) == 5
        # Last attribution should show blast radius of 5
        assert emitted[-1].affected_flows == 5

    @pytest.mark.asyncio
    async def test_invalid_event_is_skipped(self) -> None:
        """Malformed events should not raise exceptions."""
        cache = LRUHopCache(max_size=100)
        attributor = LossAttributor(cache)
        emitted = []

        async def capture(a: Any) -> None:
            emitted.append(a)

        attributor.on_attribution(capture)

        bad_events = [
            {"not": "a flow"},
            {},
            None,
        ]
        # Should not raise
        for bad in bad_events:
            try:
                await attributor.process_flows([bad])  # type: ignore[list-item]
            except Exception:
                pytest.fail("process_flows raised unexpectedly on bad input")

        assert len(emitted) == 0


# ---------------------------------------------------------------------------
# CausalGraphBuilder tests
# ---------------------------------------------------------------------------


class TestCausalGraphBuilder:
    @pytest.mark.asyncio
    async def test_graph_built_from_attribution(self) -> None:
        builder = CausalGraphBuilder()
        attribution = make_loss_attribution()
        await builder.process_attribution(attribution)
        graph = await builder.get_graph(attribution.region.value)
        assert graph is not None
        assert len(graph.nodes) >= 2

    @pytest.mark.asyncio
    async def test_root_cause_identified(self) -> None:
        builder = CausalGraphBuilder()
        attribution = make_loss_attribution(fault_domain="eastus2/SLB_MUX/mux-99")

        emitted = []

        async def capture(g: Any) -> None:
            emitted.append(g)

        builder.on_graph_built(capture)
        await builder.process_attribution(attribution)

        assert len(emitted) >= 1
        graph = emitted[-1]
        assert graph.root_cause_node_id is not None

    @pytest.mark.asyncio
    async def test_multiple_attributions_merge_into_graph(self) -> None:
        """Multiple attributions for the same fault domain merge correctly."""
        builder = CausalGraphBuilder()
        fault = "eastus2/LOAD_BALANCER/lb-01"
        for i in range(3):
            attr = make_loss_attribution(
                flow_id=f"flow-merge-{i:03d}", fault_domain=fault
            )
            await builder.process_attribution(attr)

        graph = await builder.get_graph("eastus2")
        assert graph is not None
        assert graph.root_cause_node_id == fault

    @pytest.mark.asyncio
    async def test_reset_clears_graph(self) -> None:
        builder = CausalGraphBuilder()
        attr = make_loss_attribution()
        await builder.process_attribution(attr)
        builder.reset_graph("eastus2")
        graph = await builder.get_graph("eastus2")
        # Graph exists but is empty after reset
        assert graph is None or len(graph.nodes) == 0
