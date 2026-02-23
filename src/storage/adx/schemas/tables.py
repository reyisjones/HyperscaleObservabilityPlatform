"""ADX table schemas (KQL .create-merge table commands).

Run these at environment provisioning time via the Bicep deployment
or the setup scripts. Referenced here for documentation and testing.
"""

TRACES_TABLE_SCHEMA = """
.create-merge table Traces (
    Timestamp: datetime,
    TraceId: string,
    SpanId: string,
    ParentSpanId: string,
    ServiceName: string,
    OperationName: string,
    Region: string,
    SubscriptionId: string,
    ResourceId: string,
    DurationMs: real,
    IsError: bool,
    StatusCode: string,
    Attributes: dynamic,
    Events: dynamic,
    FlowId: string
)
"""

METRICS_TABLE_SCHEMA = """
.create-merge table Metrics (
    Timestamp: datetime,
    MetricName: string,
    ServiceId: string,
    Region: string,
    ResourceId: string,
    SubscriptionId: string,
    Value: real,
    Unit: string,
    Labels: dynamic,
    IsError: bool,
    LatencyMs: real
)
"""

LOGS_TABLE_SCHEMA = """
.create-merge table Logs (
    Timestamp: datetime,
    ServiceName: string,
    Severity: string,
    TraceId: string,
    SpanId: string,
    Region: string,
    SubscriptionId: string,
    ResourceId: string,
    Body: string,
    Attributes: dynamic
)
"""

NETWORK_FLOWS_TABLE_SCHEMA = """
.create-merge table NetworkFlows (
    Timestamp: datetime,
    FlowId: string,
    TraceId: string,
    Region: string,
    SrcIp: string,
    DstIp: string,
    SrcPort: int,
    DstPort: int,
    Protocol: int,
    BytesSent: long,
    PacketsSent: long,
    PacketsDropped: long,
    DropReason: string,
    Retransmits: long,
    RttMs: real,
    HopType: string,
    ResourceId: string,
    SubscriptionId: string,
    TenantId: string
)
"""

LOSS_ATTRIBUTIONS_TABLE_SCHEMA = """
.create-merge table LossAttributions (
    Timestamp: datetime,
    AttributionId: string,
    FlowId: string,
    TraceId: string,
    Region: string,
    FaultDomain: string,
    AttributedHop: string,
    DropReason: string,
    LossRate: real,
    AffectedFlows: int,
    Confidence: real,
    BlastRadius: dynamic
)
"""

CAUSAL_GRAPHS_TABLE_SCHEMA = """
.create-merge table CausalGraphs (
    Timestamp: datetime,
    GraphId: string,
    Region: string,
    NodeCount: int,
    EdgeCount: int,
    RootCauseNodeId: string,
    NodesJson: string,
    EdgesJson: string
)
"""

# Continuous ingestion mapping (Event Hubs → ADX)
NETWORK_FLOWS_INGESTION_MAPPING = """
.create-or-alter table NetworkFlows ingestion json mapping 'NetworkFlowsMapping' ```
[
    {"column":"Timestamp","path":"$.timestamp","datatype":"datetime"},
    {"column":"FlowId","path":"$.flow_id","datatype":"string"},
    {"column":"TraceId","path":"$.trace_id","datatype":"string"},
    {"column":"Region","path":"$.region","datatype":"string"},
    {"column":"SrcIp","path":"$.src_ip","datatype":"string"},
    {"column":"DstIp","path":"$.dst_ip","datatype":"string"},
    {"column":"SrcPort","path":"$.src_port","datatype":"int"},
    {"column":"DstPort","path":"$.dst_port","datatype":"int"},
    {"column":"Protocol","path":"$.protocol","datatype":"int"},
    {"column":"BytesSent","path":"$.bytes_sent","datatype":"long"},
    {"column":"PacketsSent","path":"$.packets_sent","datatype":"long"},
    {"column":"PacketsDropped","path":"$.packets_dropped","datatype":"long"},
    {"column":"DropReason","path":"$.drop_reason","datatype":"string"},
    {"column":"Retransmits","path":"$.retransmits","datatype":"long"},
    {"column":"RttMs","path":"$.rtt_ms","datatype":"real"},
    {"column":"HopType","path":"$.hop_type","datatype":"string"},
    {"column":"ResourceId","path":"$.resource_id","datatype":"string"},
    {"column":"SubscriptionId","path":"$.subscription_id","datatype":"string"},
    {"column":"TenantId","path":"$.tenant_id","datatype":"string"}
]
```
"""

ALL_SCHEMAS = [
    TRACES_TABLE_SCHEMA,
    METRICS_TABLE_SCHEMA,
    LOGS_TABLE_SCHEMA,
    NETWORK_FLOWS_TABLE_SCHEMA,
    LOSS_ATTRIBUTIONS_TABLE_SCHEMA,
    CAUSAL_GRAPHS_TABLE_SCHEMA,
]
