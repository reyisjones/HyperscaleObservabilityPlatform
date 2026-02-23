"""Per-packet journey reconstruction tool.

Reconstructs the full hop-by-hop path of a network flow
from telemetry stored in ADX, building a PacketJourney object
with timing, loss, and drop reason at each hop.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import structlog

from src.shared.models.telemetry import (
    DropReason,
    HopType,
    PacketHop,
    PacketJourney,
    Region,
)
from src.shared.utils.helpers import generate_id, utc_now
from src.storage.adx.client import ADXQueryClient

log = structlog.get_logger(__name__)


class JourneyReconstructTool:
    """Reconstructs per-packet journeys from ADX telemetry data."""

    def __init__(self, adx_client: ADXQueryClient) -> None:
        self._adx = adx_client

    async def reconstruct(self, flow_id: str) -> Optional[PacketJourney]:
        """Build a complete PacketJourney for the given flow_id."""
        rows = await self._adx.query_packet_journey(flow_id)
        if not rows:
            log.warning("journey_not_found", flow_id=flow_id)
            return None

        hops = []
        for idx, row in enumerate(rows):
            hop_type_str = row.get("HopType") or "SDN_OVERLAY"
            try:
                hop_type = HopType(hop_type_str)
            except ValueError:
                hop_type = HopType.SDN_OVERLAY

            drop_reason_str = row.get("DropReason")
            drop_reason = None
            if drop_reason_str:
                try:
                    drop_reason = DropReason(drop_reason_str)
                except ValueError:
                    drop_reason = DropReason.UNKNOWN

            ts_raw = row.get("Timestamp")
            ts = datetime.fromisoformat(str(ts_raw)) if ts_raw else utc_now()

            hop = PacketHop(
                hop_index=idx,
                hop_type=hop_type,
                device_id=row.get("ResourceId") or "unknown",
                device_region=Region(row.get("Region", "eastus2")),
                ingress_timestamp=ts,
                egress_timestamp=None,  # Would come from the next row's ingress
                packet_dropped=row.get("PacketsDropped", 0) > 0,
                drop_reason=drop_reason,
            )
            hops.append(hop)

        # Fill egress timestamps from next hop's ingress
        for i in range(len(hops) - 1):
            hops[i] = PacketHop(
                **{**hops[i].model_dump(), "egress_timestamp": hops[i + 1].ingress_timestamp}
            )

        total_loss = any(h.packet_dropped for h in hops)
        final_verdict = next((h.drop_reason for h in hops if h.packet_dropped), None)

        journey = PacketJourney(
            journey_id=generate_id("journey-"),
            flow_id=flow_id,
            trace_id=rows[0].get("TraceId") if rows else None,
            packet_seq=0,
            hops=hops,
            total_loss=total_loss,
            final_verdict=final_verdict,
        )

        log.info(
            "journey_reconstructed",
            flow_id=flow_id,
            hop_count=len(hops),
            total_loss=total_loss,
            total_latency_us=journey.total_latency_us,
        )
        return journey

    async def reconstruct_bulk(self, flow_ids: list[str]) -> list[PacketJourney]:
        """Reconstruct journeys for multiple flows."""
        results = []
        for fid in flow_ids:
            journey = await self.reconstruct(fid)
            if journey:
                results.append(journey)
        return results
