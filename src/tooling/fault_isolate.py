"""Fault domain isolation engine.

Narrows down the root cause of a network fault to a specific
infrastructure component (VNET, SLB cluster, MUX, Host vSwitch).

Uses divide-and-conquer: starts with region-level scope and
progressively narrows to zone → cluster → device level.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import structlog

from src.shared.models.telemetry import HopType
from src.storage.adx.client import ADXQueryClient

log = structlog.get_logger(__name__)


@dataclass
class FaultScope:
    """Represents a progressively narrowed fault scope."""

    level: str  # "region" | "zone" | "cluster" | "device"
    identifier: str
    loss_rate: float
    flow_count: int
    child_scopes: list["FaultScope"] = field(default_factory=list)
    is_isolated: bool = False


@dataclass
class IsolationResult:
    """Final result of fault domain isolation."""

    isolated: bool
    fault_level: str
    fault_identifier: str
    hop_type: str
    loss_rate: float
    affected_flows: int
    confidence: float
    isolation_path: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)


class FaultIsolateTool:
    """Iteratively narrows fault scope from region → device level."""

    def __init__(self, adx_client: ADXQueryClient) -> None:
        self._adx = adx_client

    async def isolate(
        self,
        resource_id: str,
        window_minutes: int = 30,
        loss_threshold: float = 0.001,
    ) -> IsolationResult:
        """Run multi-level fault isolation for a given resource."""
        log.info("fault_isolation_started", resource_id=resource_id)

        # Step 1: Region-level check
        region_kql = f"""
LossAttributions
| where Timestamp >= ago({window_minutes}m)
| where FaultDomain contains '{resource_id}'
| summarize
    AvgLossRate = avg(LossRate),
    FlowCount = dcount(FlowId),
    DominantHop = arg_max(count(), AttributedHop)
  by Region
| order by AvgLossRate desc
"""
        region_rows = await self._adx.query(region_kql)

        if not region_rows:
            return IsolationResult(
                isolated=False,
                fault_level="unknown",
                fault_identifier=resource_id,
                hop_type="UNKNOWN",
                loss_rate=0.0,
                affected_flows=0,
                confidence=0.0,
                recommendations=["No loss data found. Check telemetry coverage for this resource."],
            )

        top_region = region_rows[0]

        # Step 2: Drill into cluster level
        cluster_kql = f"""
LossAttributions
| where Timestamp >= ago({window_minutes}m)
| where FaultDomain contains '{resource_id}'
| where Region == '{top_region.get("Region", "")}'
| summarize
    AvgLossRate = avg(LossRate),
    FlowCount = dcount(FlowId),
    Confidence = avg(Confidence)
  by FaultDomain, AttributedHop, DropReason
| order by AvgLossRate desc
| limit 10
"""
        cluster_rows = await self._adx.query(cluster_kql)

        if not cluster_rows:
            return IsolationResult(
                isolated=True,
                fault_level="region",
                fault_identifier=str(top_region.get("Region", "unknown")),
                hop_type=str(top_region.get("DominantHop", "UNKNOWN")),
                loss_rate=float(top_region.get("AvgLossRate", 0.0)),
                affected_flows=int(top_region.get("FlowCount", 0)),
                confidence=0.6,
                isolation_path=[str(top_region.get("Region", ""))],
                recommendations=self._generate_recommendations(
                    str(top_region.get("DominantHop", "")), "region"
                ),
            )

        top_cluster = cluster_rows[0]
        fault_domain = str(top_cluster.get("FaultDomain", resource_id))
        hop_type = str(top_cluster.get("AttributedHop", "UNKNOWN"))
        loss_rate = float(top_cluster.get("AvgLossRate", 0.0))
        flow_count = int(top_cluster.get("FlowCount", 0))
        confidence = float(top_cluster.get("Confidence", 0.5))

        parts = fault_domain.split("/")
        isolation_path = parts if len(parts) > 1 else [fault_domain]

        return IsolationResult(
            isolated=True,
            fault_level="cluster" if len(parts) >= 3 else "region",
            fault_identifier=fault_domain,
            hop_type=hop_type,
            loss_rate=loss_rate,
            affected_flows=flow_count,
            confidence=confidence,
            isolation_path=isolation_path,
            recommendations=self._generate_recommendations(hop_type, fault_domain),
        )

    def _generate_recommendations(self, hop_type: str, fault_domain: str) -> list[str]:
        """Generate actionable remediation recommendations based on hop type."""
        recs: list[str] = []

        if hop_type == HopType.LOAD_BALANCER.value:
            recs += [
                "Check LB health probe success rate in Azure Monitor",
                "Verify backend pool members are healthy",
                "Review connection draining timeout settings",
                "Check for asymmetric routing in the LB rule configuration",
            ]
        elif hop_type == HopType.SLB_MUX.value:
            recs += [
                "Review SLB MUX capacity utilization metrics",
                "Check for MUX failover events in the last 30 minutes",
                "Verify BGP peering status between MUX and TORs",
                "Escalate to Azure Networking if MUX count is below threshold",
            ]
        elif hop_type == HopType.HOST_VSWITCH.value:
            recs += [
                "Check host CPU/memory utilization (vSwitch starvation)",
                "Review VM density on affected hosts",
                "Check SR-IOV configuration on affected NICs",
                "Inspect host networking driver version for known bugs",
            ]
        elif hop_type == HopType.VNET_GATEWAY.value:
            recs += [
                "Check VNET Gateway SKU bandwidth limits",
                "Review BGP route table for routing loops",
                "Monitor gateway connection state in Azure Portal",
                "Consider scaling up gateway SKU if throughput is saturated",
            ]
        elif hop_type == HopType.SDN_OVERLAY.value:
            recs += [
                "Check SDN overlay controller reachability",
                "Review VXLAN/NVGRE tunnel health metrics",
                "Verify policy table consistency across affected hosts",
                "Check for recent SDN policy updates that could cause drops",
            ]
        else:
            recs += [
                f"Investigate fault domain: {fault_domain}",
                "Collect packet captures at the identified hop",
                "Review Azure Service Health for known incidents",
            ]

        return recs
