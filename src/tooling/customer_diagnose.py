"""Customer self-diagnosis workflow tool.

Enables customers to independently diagnose connectivity and
packet-loss issues for their Azure subscriptions without
requiring direct access to internal telemetry.

Workflow:
1. Customer provides their subscription ID and (optionally) resource ID
2. Tool queries aggregated and anonymized data scoped to their subscription
3. Returns a structured diagnostic report with:
   - Loss rate summary
   - Most common drop reasons
   - Affected services
   - Recommended actions
4. Provides a shareable incident summary (for escalation to Azure Support)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import structlog

from src.storage.adx.client import ADXQueryClient

log = structlog.get_logger(__name__)


@dataclass
class DiagnosticFinding:
    severity: str  # INFO | WARNING | ERROR | CRITICAL
    category: str
    description: str
    recommendation: str


@dataclass
class CustomerDiagnosticReport:
    """Self-service diagnostic report for a customer subscription."""

    subscription_id: str
    resource_id: Optional[str]
    window_minutes: int
    generated_at: str
    total_flows: int
    total_drops: int
    overall_loss_rate: float
    findings: list[DiagnosticFinding] = field(default_factory=list)
    affected_destinations: list[str] = field(default_factory=list)
    top_drop_reasons: list[dict] = field(default_factory=list)  # type: ignore[type-arg]
    slo_impact: Optional[str] = None
    escalation_summary: Optional[str] = None

    @property
    def health_status(self) -> str:
        if self.overall_loss_rate > 0.05:
            return "CRITICAL"
        if self.overall_loss_rate > 0.01:
            return "DEGRADED"
        if self.overall_loss_rate > 0.001:
            return "WARNING"
        return "HEALTHY"


class CustomerDiagnoseTool:
    """Generates self-service diagnostic reports scoped to a subscription."""

    def __init__(self, adx_client: ADXQueryClient) -> None:
        self._adx = adx_client

    async def diagnose(
        self,
        subscription_id: str,
        resource_id: Optional[str] = None,
        window_minutes: int = 60,
    ) -> CustomerDiagnosticReport:
        """Run full diagnostic for a customer subscription."""
        from src.shared.utils.helpers import utc_now

        log.info(
            "customer_diagnosis_started",
            subscription_id=subscription_id,
            resource_id=resource_id,
        )

        resource_filter = f"| where ResourceId == '{resource_id}'" if resource_id else ""

        # Flow summary
        flow_kql = f"""
NetworkFlows
| where Timestamp >= ago({window_minutes}m)
| where SubscriptionId == '{subscription_id}'
{resource_filter}
| summarize
    TotalFlows = count(),
    TotalPackets = sum(PacketsSent),
    TotalDrops = sum(PacketsDropped),
    TopDestinations = make_set(DstIp, 20),
    DropReasonCounts = bag_pack_columns(DropReason, count())
"""
        flow_rows = await self._adx.query(flow_kql)
        flow_data = flow_rows[0] if flow_rows else {}

        total_flows = int(flow_data.get("TotalFlows", 0))
        total_packets = int(flow_data.get("TotalPackets", 0))
        total_drops = int(flow_data.get("TotalDrops", 0))
        loss_rate = total_drops / total_packets if total_packets > 0 else 0.0

        # Drop reason breakdown
        drop_kql = f"""
NetworkFlows
| where Timestamp >= ago({window_minutes}m)
| where SubscriptionId == '{subscription_id}'
| where PacketsDropped > 0
{resource_filter}
| summarize Count = count(), TotalDrops = sum(PacketsDropped) by DropReason
| order by TotalDrops desc
| limit 10
"""
        drop_rows = await self._adx.query(drop_kql)

        # Build findings
        findings = self._generate_findings(loss_rate, drop_rows, total_flows)

        # SLO impact
        slo_impact = None
        if loss_rate > 0.001:
            slo_impact = (
                f"Loss rate of {loss_rate:.2%} may impact your service SLO. "
                "Estimated error budget consumption: "
                f"{min(loss_rate * 100, 100):.1f}x above target."
            )

        # Escalation summary
        escalation_summary = None
        if any(f.severity in ("ERROR", "CRITICAL") for f in findings):
            escalation_summary = (
                f"Subscription {subscription_id} experiencing {loss_rate:.2%} packet loss "
                f"over the last {window_minutes} minutes. "
                f"Top drop reason: {drop_rows[0].get('DropReason', 'N/A') if drop_rows else 'N/A'}. "
                "Please reference this report when contacting Azure Support."
            )

        report = CustomerDiagnosticReport(
            subscription_id=subscription_id,
            resource_id=resource_id,
            window_minutes=window_minutes,
            generated_at=utc_now().isoformat(),
            total_flows=total_flows,
            total_drops=total_drops,
            overall_loss_rate=loss_rate,
            findings=findings,
            affected_destinations=list(flow_data.get("TopDestinations") or [])[:20],
            top_drop_reasons=drop_rows[:5],
            slo_impact=slo_impact,
            escalation_summary=escalation_summary,
        )

        log.info(
            "customer_diagnosis_completed",
            subscription_id=subscription_id,
            health=report.health_status,
            loss_rate=loss_rate,
        )
        return report

    def _generate_findings(
        self,
        loss_rate: float,
        drop_rows: list[dict],  # type: ignore[type-arg]
        total_flows: int,
    ) -> list[DiagnosticFinding]:
        findings: list[DiagnosticFinding] = []

        if loss_rate == 0.0:
            findings.append(
                DiagnosticFinding(
                    severity="INFO",
                    category="Connectivity",
                    description="No packet loss detected in the selected time window.",
                    recommendation="No action required.",
                )
            )
            return findings

        if loss_rate > 0.05:
            findings.append(
                DiagnosticFinding(
                    severity="CRITICAL",
                    category="Packet Loss",
                    description=f"Critical packet loss rate: {loss_rate:.2%}",
                    recommendation=(
                        "Immediately check your VM/service health. "
                        "Review NSG rules and routing tables. "
                        "Contact Azure Support if loss persists > 5 minutes."
                    ),
                )
            )
        elif loss_rate > 0.01:
            findings.append(
                DiagnosticFinding(
                    severity="ERROR",
                    category="Packet Loss",
                    description=f"High packet loss rate: {loss_rate:.2%}",
                    recommendation=(
                        "Check Azure Service Health for regional incidents. "
                        "Review your NSG and UDR configurations. "
                        "Monitor for trend improvement."
                    ),
                )
            )
        elif loss_rate > 0.001:
            findings.append(
                DiagnosticFinding(
                    severity="WARNING",
                    category="Packet Loss",
                    description=f"Elevated packet loss: {loss_rate:.2%}",
                    recommendation=(
                        "Monitor closely. Check application-level retransmit counts. "
                        "Consider enabling Accelerated Networking if not already active."
                    ),
                )
            )

        for drop_row in drop_rows[:3]:
            reason = drop_row.get("DropReason", "UNKNOWN")
            count = drop_row.get("Count", 0)
            findings.append(
                DiagnosticFinding(
                    severity="WARNING",
                    category="Drop Reason",
                    description=f"Drop reason '{reason}' seen {count} times",
                    recommendation=self._recommendation_for_drop_reason(reason),
                )
            )

        return findings

    def _recommendation_for_drop_reason(self, reason: str) -> str:
        mapping = {
            "POLICY_DENY": "Review your NSG rules and Azure Firewall policies for unintended deny rules.",
            "ACL_DROP": "Check your custom route tables and access control list configurations.",
            "QUEUE_FULL": "Reduce VM or NIC throughput. Consider upgrading VM SKU for higher bandwidth.",
            "TTL_EXCEEDED": "Investigate routing loops. Check UDR configurations for circular routes.",
            "INVALID_HEADER": "Possible misbehaving application or NIC driver issue. Check VM logs.",
            "MTU_EXCEEDED": "Enable 'Jumbo Frames' or reduce MTU in application/OS settings.",
            "SLB_OVERLOAD": "Azure infrastructure is experiencing load. Monitor Azure Service Health.",
            "HOST_THROTTLE": "Your VM is being throttled due to disk or network limits. Check metrics.",
        }
        return mapping.get(reason, f"Investigate drop reason '{reason}' in Azure Monitor logs.")
