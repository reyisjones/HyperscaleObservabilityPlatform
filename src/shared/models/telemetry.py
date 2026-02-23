"""Shared data models for the Hyperscale Observability Platform."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class Region(str, enum.Enum):
    EAST_US = "eastus"
    EAST_US_2 = "eastus2"
    WEST_US = "westus"
    WEST_US_2 = "westus2"
    WEST_US_3 = "westus3"
    NORTH_EUROPE = "northeurope"
    WEST_EUROPE = "westeurope"
    SOUTHEAST_ASIA = "southeastasia"
    AUSTRALIA_EAST = "australiaeast"
    JAPAN_EAST = "japaneast"
    UK_SOUTH = "uksouth"
    CANADA_CENTRAL = "canadacentral"
    BRAZIL_SOUTH = "brazilsouth"


class Protocol(int, enum.Enum):
    TCP = 6
    UDP = 17
    ICMP = 1


class DropReason(str, enum.Enum):
    POLICY_DENY = "POLICY_DENY"
    ACL_DROP = "ACL_DROP"
    QUEUE_FULL = "QUEUE_FULL"
    TTL_EXCEEDED = "TTL_EXCEEDED"
    INVALID_HEADER = "INVALID_HEADER"
    MTU_EXCEEDED = "MTU_EXCEEDED"
    SLB_OVERLOAD = "SLB_OVERLOAD"
    HOST_THROTTLE = "HOST_THROTTLE"
    UNKNOWN = "UNKNOWN"


class HopType(str, enum.Enum):
    VNET_GATEWAY = "VNET_GATEWAY"
    LOAD_BALANCER = "LOAD_BALANCER"
    SLB_MUX = "SLB_MUX"
    HOST_VSWITCH = "HOST_VSWITCH"
    SDN_OVERLAY = "SDN_OVERLAY"
    PHYSICAL_NIC = "PHYSICAL_NIC"


# ---------------------------------------------------------------------------
# Core telemetry models
# ---------------------------------------------------------------------------


class NetworkFlow(BaseModel):
    """Represents a single observed network flow event."""

    flow_id: str = Field(..., description="Unique flow identifier (FNV1a hash of 5-tuple)")
    trace_id: Optional[str] = Field(None, description="OTEL trace ID if correlated")
    timestamp: datetime = Field(..., description="Timestamp of observation (UTC)")
    region: Region
    src_ip: str
    dst_ip: str
    src_port: int = Field(..., ge=0, le=65535)
    dst_port: int = Field(..., ge=0, le=65535)
    protocol: Protocol
    bytes_sent: int = Field(..., ge=0)
    packets_sent: int = Field(..., ge=0)
    packets_dropped: int = Field(default=0, ge=0)
    drop_reason: Optional[DropReason] = None
    retransmits: int = Field(default=0, ge=0)
    rtt_ms: Optional[float] = Field(None, ge=0)
    hop_type: Optional[HopType] = None
    resource_id: Optional[str] = None
    subscription_id: Optional[str] = None
    tenant_id: Optional[str] = None

    @property
    def loss_rate(self) -> float:
        """Packet loss rate as a fraction [0, 1]."""
        if self.packets_sent == 0:
            return 0.0
        return self.packets_dropped / self.packets_sent


class LossAttributionEvent(BaseModel):
    """Result of packet-loss attribution for a flow."""

    attribution_id: str
    flow_id: str
    trace_id: Optional[str] = None
    timestamp: datetime
    region: Region
    fault_domain: str = Field(..., description="The identified fault domain (e.g. SLB cluster ID)")
    attributed_hop: HopType
    drop_reason: DropReason
    loss_rate: float = Field(..., ge=0, le=1)
    affected_flows: int = Field(default=1, ge=1)
    confidence: float = Field(..., ge=0, le=1, description="Attribution confidence [0,1]")
    blast_radius: Optional[list[str]] = Field(
        default=None, description="Other flow IDs sharing this fault domain"
    )


class PacketHop(BaseModel):
    """Represents one hop in a packet's traversal path."""

    hop_index: int
    hop_type: HopType
    device_id: str
    device_region: Region
    ingress_timestamp: datetime
    egress_timestamp: Optional[datetime] = None
    queuing_delay_us: Optional[float] = Field(None, ge=0)
    packet_dropped: bool = False
    drop_reason: Optional[DropReason] = None

    @property
    def transit_time_us(self) -> Optional[float]:
        if self.egress_timestamp is None:
            return None
        delta = self.egress_timestamp - self.ingress_timestamp
        return delta.total_seconds() * 1_000_000


class PacketJourney(BaseModel):
    """Complete per-packet hop-by-hop reconstruction."""

    journey_id: str
    flow_id: str
    trace_id: Optional[str] = None
    packet_seq: int
    hops: list[PacketHop]
    total_loss: bool = False
    final_verdict: Optional[DropReason] = None

    @property
    def total_latency_us(self) -> float:
        """Sum of all hop transit times."""
        total = 0.0
        for hop in self.hops:
            if hop.transit_time_us is not None:
                total += hop.transit_time_us
        return total


class CausalGraphNode(BaseModel):
    """Node in the causal packet traversal graph."""

    node_id: str
    node_type: HopType
    device_id: str
    region: Region
    loss_count: int = 0
    drop_reason: Optional[DropReason] = None


class CausalGraphEdge(BaseModel):
    """Edge (connection) between two hops in the causal graph."""

    source_id: str
    target_id: str
    flow_count: int = Field(..., ge=1)
    dropped_flow_count: int = Field(default=0, ge=0)


class CausalGraph(BaseModel):
    """DAG representing causal packet traversal for attribution."""

    graph_id: str
    timestamp: datetime
    region: Region
    nodes: list[CausalGraphNode]
    edges: list[CausalGraphEdge]
    root_cause_node_id: Optional[str] = None


class SLOStatus(BaseModel):
    """SLO compliance status for a service."""

    service_id: str
    region: Region
    window_start: datetime
    window_end: datetime
    availability_target: float = Field(default=0.9999, ge=0, le=1)
    availability_actual: float = Field(..., ge=0, le=1)
    p99_latency_ms_target: float
    p99_latency_ms_actual: float
    error_budget_remaining: float = Field(..., ge=0, le=1)
    slo_met: bool

    @property
    def breach_risk(self) -> str:
        if self.error_budget_remaining > 0.5:
            return "LOW"
        if self.error_budget_remaining > 0.1:
            return "MEDIUM"
        return "HIGH"


class TelemetryEvent(BaseModel):
    """Generic wrapper for any telemetry event on the platform."""

    event_id: str
    event_type: str
    timestamp: datetime
    region: Region
    source_component: str
    payload: dict  # type: ignore[type-arg]
    schema_version: str = "1.0"
