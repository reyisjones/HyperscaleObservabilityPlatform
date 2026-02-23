"""Blast-radius detection tool.

Determines the scope of impact when a fault domain is identified.
Returns all flows, services, subscriptions, and regions affected
by a given fault within a configurable time window.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import structlog

from src.storage.adx.client import ADXQueryClient

log = structlog.get_logger(__name__)


@dataclass
class BlastRadiusReport:
    """Summary of the blast radius for a fault domain."""

    fault_domain: str
    window_minutes: int
    total_flows_affected: int
    total_attributions: int
    avg_loss_rate: float
    max_loss_rate: float
    attributed_hop: str
    primary_drop_reason: str
    affected_regions: list[str] = field(default_factory=list)
    affected_subscriptions: list[str] = field(default_factory=list)
    affected_services: list[str] = field(default_factory=list)
    blast_radius_flow_ids: list[str] = field(default_factory=list)
    risk_level: str = "UNKNOWN"

    def __post_init__(self) -> None:
        if self.total_flows_affected >= 10000:
            self.risk_level = "CRITICAL"
        elif self.total_flows_affected >= 1000:
            self.risk_level = "HIGH"
        elif self.total_flows_affected >= 100:
            self.risk_level = "MEDIUM"
        else:
            self.risk_level = "LOW"


class BlastDetectTool:
    """Detects and quantifies blast radius for a given fault domain."""

    def __init__(self, adx_client: ADXQueryClient) -> None:
        self._adx = adx_client

    async def detect(
        self,
        fault_domain: str,
        window_minutes: int = 15,
    ) -> BlastRadiusReport:
        """Compute the blast radius for a fault domain."""

        # Primary blast radius query
        summary_kql = f"""
LossAttributions
| where Timestamp >= ago({window_minutes}m)
| where FaultDomain == '{fault_domain}'
| summarize
    TotalAttributions = count(),
    AvgLossRate = avg(LossRate),
    MaxLossRate = max(LossRate),
    FlowIds = make_set(FlowId, 10000),
    PrimaryHop = any(AttributedHop),
    PrimaryDropReason = any(DropReason)
  by FaultDomain
"""
        summary_rows = await self._adx.query(summary_kql)

        if not summary_rows:
            log.warning("blast_radius_no_data", fault_domain=fault_domain)
            return BlastRadiusReport(
                fault_domain=fault_domain,
                window_minutes=window_minutes,
                total_flows_affected=0,
                total_attributions=0,
                avg_loss_rate=0.0,
                max_loss_rate=0.0,
                attributed_hop="UNKNOWN",
                primary_drop_reason="UNKNOWN",
            )

        row = summary_rows[0]
        flow_ids = row.get("FlowIds") or []

        # Get affected regions, subscriptions, services from flows table
        scope_kql = f"""
NetworkFlows
| where Timestamp >= ago({window_minutes}m)
| where FlowId in ({','.join(f"'{f}'" for f in flow_ids[:500])})
| summarize
    Regions = make_set(Region),
    Subscriptions = make_set(SubscriptionId),
    TotalUniqueFlows = dcount(FlowId)
"""
        scope_rows = await self._adx.query(scope_kql)
        scope = scope_rows[0] if scope_rows else {}

        # Services from traces
        svc_kql = f"""
Traces
| where Timestamp >= ago({window_minutes}m)
| where FlowId in ({','.join(f"'{f}'" for f in flow_ids[:500])})
| summarize Services = make_set(ServiceName)
"""
        svc_rows = await self._adx.query(svc_kql)
        services = svc_rows[0].get("Services", []) if svc_rows else []

        report = BlastRadiusReport(
            fault_domain=fault_domain,
            window_minutes=window_minutes,
            total_flows_affected=scope.get("TotalUniqueFlows", len(flow_ids)),
            total_attributions=row.get("TotalAttributions", 0),
            avg_loss_rate=row.get("AvgLossRate", 0.0),
            max_loss_rate=row.get("MaxLossRate", 0.0),
            attributed_hop=row.get("PrimaryHop", "UNKNOWN"),
            primary_drop_reason=row.get("PrimaryDropReason", "UNKNOWN"),
            affected_regions=scope.get("Regions", []),
            affected_subscriptions=scope.get("Subscriptions", []),
            affected_services=list(services),
            blast_radius_flow_ids=list(flow_ids)[:1000],
        )

        log.info(
            "blast_radius_detected",
            fault_domain=fault_domain,
            total_flows=report.total_flows_affected,
            risk=report.risk_level,
            regions=report.affected_regions,
        )
        return report
