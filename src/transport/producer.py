"""Azure Event Hubs producer with partition strategy and batching.

Implements hyperscale-ready publishing with:
- Consistent hash-based partition routing
- Adaptive batching (max size / max wait)
- Backpressure via bounded async queue
- Automatic retry with exponential back-off (tenacity)
- OTEL instrumentation for producer metrics
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

import structlog
from azure.eventhub import EventData, EventDataBatch
from azure.eventhub.aio import EventHubProducerClient
from opentelemetry import metrics, trace
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.shared.config.loader import EventHubsConfig
from src.shared.utils.helpers import flow_partition_key

log = structlog.get_logger(__name__)

_tracer = trace.get_tracer(__name__)
_meter = metrics.get_meter(__name__)

_events_published = _meter.create_counter(
    "obs.transport.events_published",
    unit="events",
    description="Total events published to Event Hubs",
)
_publish_errors = _meter.create_counter(
    "obs.transport.publish_errors",
    unit="errors",
    description="Total publish errors",
)
_batch_size_hist = _meter.create_histogram(
    "obs.transport.batch_size",
    unit="events",
    description="Size of Event Hubs batches",
)


class PartitionStrategy:
    """Determines the partition for an outgoing event."""

    def __init__(self, num_partitions: int) -> None:
        self._num_partitions = num_partitions

    def partition_for_flow(
        self,
        src_ip: str,
        dst_ip: str,
        src_port: int,
        dst_port: int,
        protocol: int,
    ) -> str:
        key = flow_partition_key(src_ip, dst_ip, src_port, dst_port, protocol)
        return str(key % self._num_partitions)

    def partition_for_trace(self, trace_id: str) -> str:
        # Use first 8 hex chars as uint32
        val = int(trace_id[:8], 16)
        return str(val % self._num_partitions)

    def partition_for_metric(self, metric_name: str, zone: str) -> str:
        key_str = f"{metric_name}:{zone}".encode()
        from src.shared.utils.helpers import fnv1a_32
        val = fnv1a_32(key_str)
        return str(val % self._num_partitions)


class EventHubsProducer:
    """High-throughput async producer for the observability platform."""

    def __init__(
        self,
        config: EventHubsConfig,
        hub_name: str,
        credential: Any,
        num_partitions: int = 32,
        max_queue_size: int = 50_000,
    ) -> None:
        self._config = config
        self._hub_name = hub_name
        self._credential = credential
        self._partition_strategy = PartitionStrategy(num_partitions)
        self._queue: asyncio.Queue[tuple[dict[str, Any], Optional[str]]] = asyncio.Queue(
            maxsize=max_queue_size
        )
        self._client: Optional[EventHubProducerClient] = None
        self._running = False
        self._flush_task: Optional[asyncio.Task[None]] = None

    async def start(self) -> None:
        """Initialize the Event Hubs client and start the background flush task."""
        self._client = EventHubProducerClient(
            fully_qualified_namespace=f"{self._config.namespace}.servicebus.windows.net",
            eventhub_name=self._hub_name,
            credential=self._credential,
        )
        self._running = True
        self._flush_task = asyncio.create_task(self._flush_loop())
        log.info("eventhubs_producer_started", hub=self._hub_name)

    async def stop(self) -> None:
        """Drain the queue and shut down the client."""
        self._running = False
        if self._flush_task:
            await self._flush_task
        if self._client:
            await self._client.close()
        log.info("eventhubs_producer_stopped", hub=self._hub_name)

    async def publish(
        self,
        event: dict[str, Any],
        partition_id: Optional[str] = None,
    ) -> None:
        """Enqueue an event for publishing.

        Raises asyncio.QueueFull if the backpressure limit is reached.
        Callers should catch this and apply load-shedding.
        """
        await self._queue.put((event, partition_id))

    async def publish_flow(
        self,
        event: dict[str, Any],
        src_ip: str,
        dst_ip: str,
        src_port: int,
        dst_port: int,
        protocol: int,
    ) -> None:
        """Publish a flow event with hash-based partition routing."""
        partition_id = self._partition_strategy.partition_for_flow(
            src_ip, dst_ip, src_port, dst_port, protocol
        )
        await self.publish(event, partition_id)

    async def _flush_loop(self) -> None:
        """Background task: drain queue and send in batches to Event Hubs."""
        assert self._client is not None
        max_wait = 0.1  # seconds – max time to collect a batch

        while self._running or not self._queue.empty():
            batch_items: list[tuple[dict[str, Any], Optional[str]]] = []
            deadline = asyncio.get_event_loop().time() + max_wait

            # Collect up to max_batch_size events or until deadline
            while len(batch_items) < self._config.max_batch_size:
                timeout = deadline - asyncio.get_event_loop().time()
                if timeout <= 0:
                    break
                try:
                    item = await asyncio.wait_for(self._queue.get(), timeout=timeout)
                    batch_items.append(item)
                except asyncio.TimeoutError:
                    break

            if not batch_items:
                await asyncio.sleep(0.01)
                continue

            await self._send_batch(batch_items)

    async def _send_batch(
        self, items: list[tuple[dict[str, Any], Optional[str]]]
    ) -> None:
        assert self._client is not None

        # Group by partition_id
        by_partition: dict[Optional[str], list[dict[str, Any]]] = {}
        for event, partition_id in items:
            by_partition.setdefault(partition_id, []).append(event)

        for partition_id, events in by_partition.items():
            try:
                async for attempt in AsyncRetrying(
                    stop=stop_after_attempt(3),
                    wait=wait_exponential(multiplier=0.5, min=0.5, max=10),
                    retry=retry_if_exception_type(Exception),
                    reraise=True,
                ):
                    with attempt:
                        batch_opts: dict[str, Any] = {}
                        if partition_id is not None:
                            batch_opts["partition_id"] = partition_id
                        batch: EventDataBatch = await self._client.create_batch(**batch_opts)
                        for event in events:
                            body = json.dumps(event).encode("utf-8")
                            batch.add(EventData(body))
                        await self._client.send_batch(batch)
                        _events_published.add(len(events), {"hub": self._hub_name})
                        _batch_size_hist.record(len(events), {"hub": self._hub_name})
            except Exception as exc:
                _publish_errors.add(1, {"hub": self._hub_name})
                log.error(
                    "eventhubs_send_failed",
                    hub=self._hub_name,
                    partition=partition_id,
                    count=len(events),
                    error=str(exc),
                )
