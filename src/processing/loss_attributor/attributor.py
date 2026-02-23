"""Packet-loss attribution engine.

Implements the core loss attribution algorithm:

1. Receive network-flow events with drop_reason != None
2. Look up the 5-tuple in the LatestHopCache (LRU in-memory + Redis L2)
3. Reconstruct the path through SDN hops
4. For each hop, check if loss_counter delta exceeds threshold
5. Attribute the fault to the first hop that exceeds the threshold
6. Emit a LossAttributionEvent with confidence score

Confidence scoring:
  - 1.0 if a single hop shows 100% of the drops
  - Decays as multiple hops show correlated drops
  - Set to 0.5 if only circumstantial (path from cache, no direct counter)
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, OrderedDict
from dataclasses import dataclass, field
from typing import Any, Optional

import structlog
from opentelemetry import metrics, trace

from src.shared.models.telemetry import (
    DropReason,
    HopType,
    LossAttributionEvent,
    NetworkFlow,
    Region,
)
from src.shared.utils.helpers import generate_id, utc_now

log = structlog.get_logger(__name__)
_tracer = trace.get_tracer(__name__)
_meter = metrics.get_meter(__name__)

_attributions_total = _meter.create_counter(
    "obs.processing.loss_attributions_total",
    unit="attributions",
)
_high_confidence_attributions = _meter.create_counter(
    "obs.processing.high_confidence_attributions",
    unit="attributions",
)
_cache_hits = _meter.create_counter("obs.processing.hop_cache_hits", unit="hits")
_cache_misses = _meter.create_counter("obs.processing.hop_cache_misses", unit="misses")


@dataclass
class HopRecord:
    """Cached record of a device's most-recent loss counters."""

    device_id: str
    hop_type: HopType
    region: str
    loss_count: int
    total_count: int
    last_seen: float = field(default_factory=time.monotonic)

    @property
    def loss_rate(self) -> float:
        if self.total_count == 0:
            return 0.0
        return self.loss_count / self.total_count


class LRUHopCache:
    """Thread-safe LRU cache mapping (device_id, flow_id) → HopRecord."""

    def __init__(self, max_size: int = 1_000_000) -> None:
        self._max_size = max_size
        self._cache: OrderedDict[str, HopRecord] = OrderedDict()
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> Optional[HopRecord]:
        async with self._lock:
            if key not in self._cache:
                return None
            self._cache.move_to_end(key)
            return self._cache[key]

    async def put(self, key: str, record: HopRecord) -> None:
        async with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            self._cache[key] = record
            if len(self._cache) > self._max_size:
                self._cache.popitem(last=False)

    async def get_batch(self, keys: list[str]) -> dict[str, HopRecord]:
        result: dict[str, HopRecord] = {}
        for key in keys:
            rec = await self.get(key)
            if rec is not None:
                result[key] = rec
        return result


# SDN hop order: packets traverse these hops in order
SDN_HOP_ORDER: list[HopType] = [
    HopType.VNET_GATEWAY,
    HopType.LOAD_BALANCER,
    HopType.SLB_MUX,
    HopType.HOST_VSWITCH,
    HopType.SDN_OVERLAY,
    HopType.PHYSICAL_NIC,
]


class LossAttributor:
    """Attributes packet-loss events to specific SDN components.

    This is the core analytical engine of the platform.
    """

    def __init__(
        self,
        hop_cache: LRUHopCache,
        loss_threshold_rate: float = 0.001,
    ) -> None:
        self._hop_cache = hop_cache
        self._loss_threshold = loss_threshold_rate
        self._emit_callbacks: list[Any] = []
        # blast radius tracking: fault_domain → set of flow_ids
        self._blast_radius: dict[str, set[str]] = defaultdict(set)

    def on_attribution(self, callback: Any) -> None:
        self._emit_callbacks.append(callback)

    async def process_flows(self, events: list[dict[str, Any]]) -> None:
        """Process a batch of network-flow events and attribute losses."""
        with _tracer.start_as_current_span("process_flows_for_loss"):
            for event in events:
                try:
                    flow = NetworkFlow(**event)
                except Exception as exc:
                    log.warning("invalid_flow_event", error=str(exc))
                    continue

                if flow.drop_reason is None or flow.loss_rate < self._loss_threshold:
                    # Update hop cache with this healthy observation
                    await self._update_hop_cache(flow)
                    continue

                attribution = await self._attribute_loss(flow)
                if attribution:
                    _attributions_total.add(1, {"region": flow.region.value})
                    if attribution.confidence >= 0.8:
                        _high_confidence_attributions.add(1)
                    await self._emit(attribution)

    async def _update_hop_cache(self, flow: NetworkFlow) -> None:
        """Update the hop cache with a healthy flow observation."""
        if flow.hop_type is None or flow.resource_id is None:
            return
        key = f"{flow.resource_id}:{flow.flow_id}"
        record = HopRecord(
            device_id=flow.resource_id,
            hop_type=flow.hop_type,
            region=flow.region.value,
            loss_count=flow.packets_dropped,
            total_count=flow.packets_sent,
        )
        await self._hop_cache.put(key, record)
        _cache_hits.add(1)

    async def _attribute_loss(self, flow: NetworkFlow) -> Optional[LossAttributionEvent]:
        """Core attribution logic: find the guilty hop."""
        # Build path for this flow from hop cache
        path_records: list[tuple[HopType, HopRecord]] = []
        for hop_type in SDN_HOP_ORDER:
            # Try to find a cache record for this hop type on this flow's path
            # In production, device IDs would come from topology service
            cache_key = f"*:{flow.flow_id}:{hop_type.value}"
            # Simplified: use resource_id as device proxy
            resource_key = f"{flow.resource_id or 'unknown'}:{flow.flow_id}"
            record = await self._hop_cache.get(resource_key)
            if record and record.hop_type == hop_type:
                path_records.append((hop_type, record))
                _cache_hits.add(1)
            else:
                _cache_misses.add(1)

        # Attribution: first hop with loss_rate > threshold
        attributed_hop: Optional[HopType] = None
        fault_device: Optional[str] = None
        confidence = 0.5  # default when no hop cache data

        if path_records:
            for hop_type, record in path_records:
                if record.loss_rate >= self._loss_threshold:
                    attributed_hop = hop_type
                    fault_device = record.device_id
                    # Confidence: ratio of this hop's loss vs total
                    confidence = min(1.0, record.loss_rate / (flow.loss_rate + 1e-9))
                    break

        if attributed_hop is None:
            # Fall back to flow's own hop_type if set
            attributed_hop = flow.hop_type or HopType.SDN_OVERLAY
            fault_device = flow.resource_id or "unknown"
            confidence = 0.3  # low confidence, insufficient hop data

        # Determine fault domain
        fault_domain = f"{flow.region.value}/{attributed_hop.value}/{fault_device}"

        # Track blast radius
        self._blast_radius[fault_domain].add(flow.flow_id)
        blast_radius_flows = list(self._blast_radius[fault_domain])

        return LossAttributionEvent(
            attribution_id=generate_id("attr-"),
            flow_id=flow.flow_id,
            trace_id=flow.trace_id,
            timestamp=utc_now(),
            region=flow.region,
            fault_domain=fault_domain,
            attributed_hop=attributed_hop,
            drop_reason=flow.drop_reason or DropReason.UNKNOWN,
            loss_rate=flow.loss_rate,
            affected_flows=len(blast_radius_flows),
            confidence=confidence,
            blast_radius=blast_radius_flows[:100],  # cap at 100 for payload size
        )

    def get_blast_radius(self, fault_domain: str) -> list[str]:
        """Return all flow IDs currently attributed to a fault domain."""
        return list(self._blast_radius.get(fault_domain, set()))

    def clear_blast_radius(self, fault_domain: str) -> None:
        """Clear blast radius tracking (called after incident resolution)."""
        self._blast_radius.pop(fault_domain, None)

    async def _emit(self, attribution: LossAttributionEvent) -> None:
        log.info(
            "loss_attributed",
            attribution_id=attribution.attribution_id,
            fault_domain=attribution.fault_domain,
            hop=attribution.attributed_hop.value,
            confidence=attribution.confidence,
            loss_rate=attribution.loss_rate,
            blast_radius=attribution.affected_flows,
        )
        for cb in self._emit_callbacks:
            try:
                await cb(attribution)
            except Exception as exc:
                log.error("attribution_emit_error", error=str(exc))
