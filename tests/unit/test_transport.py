"""Unit tests for the transport layer (producer and consumer)."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.shared.config.loader import EventHubsConfig
from src.transport.producer import EventHubsProducer, PartitionStrategy
from tests.conftest import make_network_flow


# ---------------------------------------------------------------------------
# PartitionStrategy tests
# ---------------------------------------------------------------------------


class TestPartitionStrategy:
    def setup_method(self) -> None:
        self.strategy = PartitionStrategy(num_partitions=32)

    def test_flow_partition_deterministic(self) -> None:
        """Same 5-tuple always maps to the same partition."""
        p1 = self.strategy.partition_for_flow("10.0.0.1", "10.0.0.2", 1234, 443, 6)
        p2 = self.strategy.partition_for_flow("10.0.0.1", "10.0.0.2", 1234, 443, 6)
        assert p1 == p2

    def test_flow_partition_bidirectional_symmetry(self) -> None:
        """Forward and reverse flows land on the same partition."""
        fwd = self.strategy.partition_for_flow("10.0.0.1", "10.0.0.2", 1234, 443, 6)
        rev = self.strategy.partition_for_flow("10.0.0.2", "10.0.0.1", 443, 1234, 6)
        assert fwd == rev

    def test_flow_partition_range(self) -> None:
        """Partition IDs are within expected range [0, num_partitions)."""
        p = self.strategy.partition_for_flow("192.168.1.1", "8.8.8.8", 55000, 53, 17)
        assert 0 <= int(p) < 32

    def test_trace_partition_deterministic(self) -> None:
        trace_id = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6"
        p1 = self.strategy.partition_for_trace(trace_id)
        p2 = self.strategy.partition_for_trace(trace_id)
        assert p1 == p2

    def test_metric_partition_deterministic(self) -> None:
        p1 = self.strategy.partition_for_metric("cpu.utilization", "zone-1")
        p2 = self.strategy.partition_for_metric("cpu.utilization", "zone-1")
        assert p1 == p2

    def test_different_flows_distribute_across_partitions(self) -> None:
        """Verify that different flows don't all land on the same partition."""
        partitions = set()
        for i in range(100):
            p = self.strategy.partition_for_flow(
                f"10.0.{i // 256}.{i % 256}", "10.0.0.2", 10000 + i, 443, 6
            )
            partitions.add(p)
        # Expect spread across multiple partitions
        assert len(partitions) > 5


# ---------------------------------------------------------------------------
# EventHubsProducer tests
# ---------------------------------------------------------------------------


class TestEventHubsProducer:
    def _make_config(self) -> EventHubsConfig:
        return EventHubsConfig(
            namespace="test-ns",
            max_batch_size=10,
            prefetch_count=50,
        )

    @pytest.mark.asyncio
    async def test_start_stop(self) -> None:
        """Producer can start and stop without errors."""
        config = self._make_config()
        mock_credential = MagicMock()

        with patch("src.transport.producer.EventHubProducerClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client_cls.return_value = mock_client
            mock_client.create_batch = AsyncMock(return_value=MagicMock())
            mock_client.send_batch = AsyncMock()
            mock_client.close = AsyncMock()

            producer = EventHubsProducer(config, "test-hub", mock_credential)
            await producer.start()
            await producer.stop()
            mock_client.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_publish_enqueues_event(self) -> None:
        """Publishing an event places it in the internal queue."""
        config = self._make_config()
        mock_credential = MagicMock()

        with patch("src.transport.producer.EventHubProducerClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client_cls.return_value = mock_client
            mock_client.close = AsyncMock()

            producer = EventHubsProducer(config, "test-hub", mock_credential)

            # Bypass start to avoid background task
            producer._client = mock_client
            producer._running = False  # Don't start flush loop

            event = {"test": "data", "timestamp": "2026-01-01T00:00:00Z"}
            await producer.publish(event)

            assert producer._queue.qsize() == 1

    @pytest.mark.asyncio
    async def test_backpressure_raises_queue_full(self) -> None:
        """Queue full raises asyncio.QueueFull under backpressure."""
        config = self._make_config()
        mock_credential = MagicMock()

        with patch("src.transport.producer.EventHubProducerClient"):
            producer = EventHubsProducer(
                config, "test-hub", mock_credential, max_queue_size=2
            )
            producer._client = MagicMock()
            producer._running = False

            await producer.publish({"event": 1})
            await producer.publish({"event": 2})

            with pytest.raises(asyncio.QueueFull):
                producer._queue.put_nowait(("extra", None))

    @pytest.mark.asyncio
    async def test_publish_flow_uses_partition_routing(self) -> None:
        """publish_flow always routes by partition, not arbitrary."""
        config = self._make_config()
        mock_credential = MagicMock()

        with patch("src.transport.producer.EventHubProducerClient"):
            producer = EventHubsProducer(config, "test-hub", mock_credential, num_partitions=32)
            producer._client = MagicMock()
            producer._running = False

            flow = make_network_flow()
            await producer.publish_flow(
                {"flow_id": flow.flow_id},
                flow.src_ip,
                flow.dst_ip,
                flow.src_port,
                flow.dst_port,
                flow.protocol.value,
            )

            assert producer._queue.qsize() == 1
            event, partition_id = producer._queue.get_nowait()
            assert partition_id is not None
            assert 0 <= int(partition_id) < 32
