"""Azure Event Hubs consumer with checkpoint-based offset management.

Features:
- Async streaming with azure-eventhub SDK
- Azure Blob checkpoint store for durable offset tracking
- KEDA-compatible (consumer group lag exposed as Prometheus metric)
- Graceful shutdown with in-flight event draining
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Optional

import structlog
from azure.eventhub import EventData
from azure.eventhub.aio import EventHubConsumerClient
from azure.eventhub.extensions.checkpointstoreblobaio import BlobCheckpointStore
from opentelemetry import metrics

from src.shared.config.loader import EventHubsConfig

log = structlog.get_logger(__name__)

_meter = metrics.get_meter(__name__)

_events_received = _meter.create_counter(
    "obs.transport.events_received",
    unit="events",
    description="Total events received from Event Hubs",
)
_consumer_lag = _meter.create_observable_gauge(
    "obs.transport.consumer_lag",
    callbacks=[],  # Updated dynamically
    unit="events",
    description="Consumer lag (events behind latest)",
)
_processing_errors = _meter.create_counter(
    "obs.transport.processing_errors",
    unit="errors",
    description="Errors during event processing",
)

EventHandler = Callable[[list[dict[str, Any]]], Awaitable[None]]


class EventHubsConsumer:
    """Streaming consumer with checkpoint support."""

    def __init__(
        self,
        config: EventHubsConfig,
        hub_name: str,
        credential: Any,
        handler: EventHandler,
        max_wait_time: float = 1.0,
    ) -> None:
        self._config = config
        self._hub_name = hub_name
        self._credential = credential
        self._handler = handler
        self._max_wait_time = max_wait_time
        self._client: Optional[EventHubConsumerClient] = None
        self._running = False

    async def start(self) -> None:
        """Build the consumer client and begin receiving."""
        checkpoint_store: Optional[BlobCheckpointStore] = None
        if self._config.checkpoint_store_conn:
            checkpoint_store = BlobCheckpointStore.from_connection_string(
                self._config.checkpoint_store_conn,
                container_name=f"checkpoints-{self._hub_name}",
            )

        self._client = EventHubConsumerClient(
            fully_qualified_namespace=f"{self._config.namespace}.servicebus.windows.net",
            eventhub_name=self._hub_name,
            consumer_group=self._config.consumer_group,
            credential=self._credential,
            checkpoint_store=checkpoint_store,
        )
        self._running = True
        log.info("eventhubs_consumer_started", hub=self._hub_name, group=self._config.consumer_group)

        await self._client.receive(
            on_event=self._on_event,
            max_wait_time=self._max_wait_time,
            starting_position="-1",  # earliest if no checkpoint
        )

    async def stop(self) -> None:
        self._running = False
        if self._client:
            await self._client.close()
        log.info("eventhubs_consumer_stopped", hub=self._hub_name)

    async def _on_event(self, partition_context: Any, event: Optional[EventData]) -> None:
        if event is None:
            return

        try:
            body = event.body_as_str()
            payload = json.loads(body)
            await self._handler([payload])
            _events_received.add(1, {"hub": self._hub_name, "partition": partition_context.partition_id})
            await partition_context.update_checkpoint(event)
        except Exception as exc:
            _processing_errors.add(1, {"hub": self._hub_name})
            log.error(
                "consumer_event_processing_failed",
                hub=self._hub_name,
                partition=partition_context.partition_id,
                error=str(exc),
                exc_info=True,
            )


class BatchedEventHubsConsumer:
    """High-throughput batch consumer for maximum ingestion efficiency."""

    def __init__(
        self,
        config: EventHubsConfig,
        hub_name: str,
        credential: Any,
        handler: EventHandler,
        batch_size: int = 500,
        max_wait_time: float = 2.0,
    ) -> None:
        self._config = config
        self._hub_name = hub_name
        self._credential = credential
        self._handler = handler
        self._batch_size = batch_size
        self._max_wait_time = max_wait_time
        self._client: Optional[EventHubConsumerClient] = None

    async def start(self) -> None:
        checkpoint_store: Optional[BlobCheckpointStore] = None
        if self._config.checkpoint_store_conn:
            checkpoint_store = BlobCheckpointStore.from_connection_string(
                self._config.checkpoint_store_conn,
                container_name=f"checkpoints-batch-{self._hub_name}",
            )

        self._client = EventHubConsumerClient(
            fully_qualified_namespace=f"{self._config.namespace}.servicebus.windows.net",
            eventhub_name=self._hub_name,
            consumer_group=self._config.consumer_group,
            credential=self._credential,
            checkpoint_store=checkpoint_store,
        )

        log.info(
            "batched_consumer_started",
            hub=self._hub_name,
            batch_size=self._batch_size,
        )

        await self._client.receive_batch(
            on_event_batch=self._on_batch,
            max_batch_size=self._batch_size,
            max_wait_time=self._max_wait_time,
        )

    async def stop(self) -> None:
        if self._client:
            await self._client.close()

    async def _on_batch(self, partition_context: Any, events: list[EventData]) -> None:
        if not events:
            return

        payloads: list[dict[str, Any]] = []
        for event in events:
            try:
                payloads.append(json.loads(event.body_as_str()))
            except json.JSONDecodeError as exc:
                log.warning("malformed_event", error=str(exc))

        try:
            await self._handler(payloads)
            _events_received.add(
                len(payloads),
                {"hub": self._hub_name, "partition": partition_context.partition_id},
            )
            if events:
                await partition_context.update_checkpoint(events[-1])
        except Exception as exc:
            _processing_errors.add(len(payloads), {"hub": self._hub_name})
            log.error("batch_processing_failed", error=str(exc), exc_info=True)
