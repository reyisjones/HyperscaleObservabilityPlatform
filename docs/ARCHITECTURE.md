# Architecture Document – Hyperscale Observability Platform

**Version:** 1.0 | **Date:** 2026-02-22

---

## 1. System Context (C4 Level 1)

```
┌───────────────────────────────────────────────────────────────────────────┐
│                        Azure Backend Network                              │
│  VMs │ VNETs │ Load Balancers │ SLB/MUX │ Host Networking │ SDN Overlay   │
└──────────────────────────┬────────────────────────────────────────────────┘
                           │ Telemetry (OTLP/gRPC, eBPF events, sFlow)
                           ▼
┌───────────────────────────────────────────────────────────────────────────┐
│               HYPERSCALE OBSERVABILITY PLATFORM                           │
│  Ingestion → Transport → Processing → Storage → Query → Visualization     │
└───────────────────────────────────────────────────────────────────────────┘
                           │
         ┌─────────────────┼─────────────────┐
         ▼                 ▼                 ▼
    Engineers          Customers         Alert Systems
   (Deep Dive)    (Self-Diagnosis)    (PagerDuty/ITSM)
```

---

## 2. Regional Topology (C4 Level 2)

Each **Azure region** runs an identical, fully autonomous stack:

```
Region: e.g., eastus2
─────────────────────────────────────────────────────────────────────
  ┌──────────────┐    ┌──────────────┐    ┌──────────────────────┐
  │  Ingestion   │    │  Transport   │    │  Processing          │
  │  Tier        │───▶│  Tier       │───▶│  Tier                │
  │  (AKS DSet)  │    │  (Event Hubs)│    │  (AKS + Svc Fabric)  │
  └──────────────┘    └──────────────┘    └──────────┬───────────┘
                                                      │
                       ┌──────────────────────────────▼────────────┐
                       │  Storage Tier                             │
                       │  Hot: ADX (15d)  Warm: Blob (90d)         │
                       │  Cold: ADLS Gen2 (7yr)                    │
                       └──────────────────────────────┬────────────┘
                                                      │
                       ┌──────────────────────────────▼────────────┐
                       │  Query / API Tier                         │
                       │  FastAPI + ADX client + GraphQL           │
                       └──────────────────────────────┬────────────┘
                                                      │
                       ┌──────────────────────────────▼────────────┐
                       │  Visualization                            │
                       │  Grafana + Azure Monitor Workbooks        │
                       └───────────────────────────────────────────┘

Cross-region replication: Event Hubs Geo-DR + ADX follower clusters
```

---

## 3. Control Plane vs Data Plane

| Concern | Data Plane | Control Plane |
|---------|-----------|---------------|
| Owner | Regional stacks | Global coordination layer |
| Latency | Sub-second | Minutes |
| Examples | Collect, route, store events | Config push, quota management, schema registry |
| Availability | 99.99% SLO | 99.9% SLO |
| State | Ephemeral / sharded | Consistent (Azure Cosmos DB / etcd) |
| Technology | Event Hubs, AKS, ADX | Azure App Configuration, Cosmos DB, Key Vault |

---

## 4. Component Architecture (C4 Level 3)

### 4.1 Ingestion Layer

```
Host / VM
  └── OTEL Collector (DaemonSet)
        ├── Receivers:  OTLP/gRPC (:4317), OTLP/HTTP (:4318),
        │               hostmetrics, ebpf_events, sflow
        ├── Processors: batch, memory_limiter, attributes,
        │               resourcedetection, tail_sampling
        └── Exporters:  OTLP → Gateway Collector(s)

Gateway Collector (Deployment, auto-scaled)
  ├── Receiver:    OTLP/gRPC from DaemonSets
  ├── Processors:  groupbyattrs, spanmetrics, adaptive_sampling
  └── Exporters:   Azure Event Hubs exporter (AMQP 1.0)
```

**Sampling Strategy:**

| Level | Method | Ratio |
|-------|--------|-------|
| Head (DaemonSet) | Probabilistic per flow hash | 10% |
| Adaptive (Gateway) | Tail sampling on error/loss events | Retain 100% anomalies |
| Emergency | Rate-limit drop | Configurable via App Config |

### 4.2 Transport Layer (Azure Event Hubs)

```
Namespace: obs-<region>-ehns (Dedicated / Premium tier)

Topics / Event Hubs:
  ├── traces-raw         (32 partitions, 1-day retention)
  ├── metrics-raw        (16 partitions, 1-day retention)
  ├── logs-raw           (32 partitions, 1-day retention)
  ├── network-flows      (64 partitions, 3-day retention)
  └── control-signals    (4 partitions, 7-day retention)

Partition Key Strategy:
  traces:       TraceID[:16] → consistent hash → partition
  metrics:      MetricName + resource.az.zone
  network-flows: SrcIP XOR DstIP XOR Protocol → FNV-1a hash
```

**Throughput Model:**

- Target: 1B events/min = **16.7M events/second**
- Average event size: 800 bytes
- Raw throughput: **13.3 GB/s per region**
- Event Hubs Dedicated Unit provides ~1 GB/s; need 14 units per region
- After 10x batch compression (LZ4): ~1.5 GB/s → **2 Dedicated Units minimum with 4 for headroom**

### 4.3 Processing Layer

```
Consumer Group: processing-cg

Stateless Processors (AKS Deployment):
  ├── FlowCorrelator      – joins spans by trace_id window (5s)
  ├── MetricAggregator    – pre-aggregates before ADX write
  └── LogEnricher         – joins logs with resource metadata

Stateful Processors (Service Fabric / AKS StatefulSet):
  ├── RetransmitDetector  – TCP retransmit counter per 5-tuple
  ├── LossAttributor      – correlates loss events to SDN hop
  └── CausalGraphBuilder  – builds DAG of packet traversal
```

**Loss Attribution Algorithm:**

```
1. Receive network-flow event with drop_reason != nil
2. Look up 5-tuple (src_ip, dst_ip, src_port, dst_port, proto)
   in LatestHopCache (Redis / in-process LRU)
3. Reconstruct path: [VNET GW] → [SLB] → [MUX] → [Host vSwitch]
4. For each hop: check loss_counter delta > threshold
5. Attribute fault to first hop where loss_delta exceeds threshold
6. Emit LossAttributionEvent { trace_id, fault_domain, hop, reason }
7. Publish to control-signals hub for alerting
```

### 4.4 Storage Layer

```
Hot Tier  (0–15 days):  Azure Data Explorer (ADX)
  Tables: Traces, Metrics, Logs, NetworkFlows, LossAttributions
  Ingestion: Event Hubs → ADX continuous ingestion connector
  Indexing:  Timestamp (sorted), TraceID, ResourceID, Region
  Query:     KQL, sub-second for last 24h

Warm Tier (15–90 days): Azure Blob Storage (Parquet, partitioned)
  Partition: year/month/day/hour/region/service
  Format:    Parquet with SNAPPY compression
  Query:     ADX External Table (Blob Storage) via KQL

Cold Tier (90d–7yr):    Azure Data Lake Storage Gen2
  Format:    Parquet + Delta Lake
  Query:     Azure Synapse / Spark on-demand
```

### 4.5 Query & API Layer

```
REST API (FastAPI, Python):
  GET /v1/traces/{trace_id}           – single trace lookup
  GET /v1/flows?src=&dst=&window=     – flow query
  GET /v1/loss-attribution?resource=  – loss events for resource
  GET /v1/packet-journey/{flow_id}    – per-packet reconstruction
  GET /v1/blast-radius?fault_domain=  – blast radius for a fault
  GET /v1/slo?service=&window=        – SLO impact view
  POST /v1/replay                     – trigger historical replay

GraphQL endpoint (for cross-entity joins):
  query { trace(id: "...") { spans { hop lossReason } } }
```

### 4.6 Network Debugging Tooling

| Tool | Function | Trigger |
|------|----------|---------|
| `journey-reconstruct` | Trace each packet hop-by-hop | TraceID or FlowID |
| `blast-detect` | Find all flows sharing a fault domain | FaultDomain ID |
| `fault-isolate` | Narrow down to VNET/SLB/Host | ResourceID |
| `incident-replay` | Replay telemetry window as if live | TimeRange |
| `customer-diagnose` | Self-service loss report | Customer Subscription ID |

---

## 5. Data Flow Sequence

```
┌───────┐  OTLP    ┌───────────┐  AMQP   ┌────────────┐  KQL
│ Host  │─────────▶│ OTEL Coll│────────▶│ Event Hubs │─────▶ ADX
│ Agent │          │ (Gateway) │         └────────────┘
└───────┘          └───────────┘               │
                                               │ Consumer
                                        ┌──────▼──────┐
                                        │  Processors │
                                        │  (AKS/SF)   │
                                        └──────┬──────┘
                                               │ Loss Events
                                        ┌──────▼──────┐
                                        │  ADX + Blob │
                                        └──────┬──────┘
                                               │ KQL Query
                                        ┌──────▼──────┐
                                        │  Query API  │
                                        │  (FastAPI)  │
                                        └──────┬──────┘
                                               │ HTTP/GraphQL
                                        ┌──────▼──────┐
                                        │   Grafana   │
                                        │   / Portal  │
                                        └─────────────┘
```

---

## 6. Non-Functional Requirements Mapping

| NFR | Design Decision |
|-----|----------------|
| Planet-scale reliability | Active/active multi-region, no global SPOF |
| Sub-minute detection | End-to-end P99 budget: ingest 5s + transport 10s + process 20s + query 5s = 40s |
| Cost efficiency | Adaptive sampling, tiered storage, reserved capacity in Event Hubs |
| Secure multi-tenancy | Entra ID RBAC, private endpoints, CMK encryption at rest |
| Progressive deployment | Feature flags via Azure App Configuration; canary via AKS traffic split |

---

## 7. Technology Trade-off Matrix

| Decision | Option A | Option B | Chosen | Reason |
|----------|----------|----------|--------|--------|
| Streaming | Apache Kafka (HDInsight) | Azure Event Hubs | **Event Hubs** | Native Azure integration, zero-ops, Kafka-compatible APIs |
| Analytical Store | M3DB / Thanos | Azure Data Explorer (ADX) | **ADX** | Sub-second KQL, auto-ingestion from Event Hubs, built-in HA |
| Custom TSDB | InfluxDB / VictoriaMetrics | Azure Managed Prometheus | **Managed Prometheus** | Zero-ops, Grafana native, AKS integration |
| Compute | Service Fabric | AKS | **AKS + SF** | AKS for stateless, SF actors for stateful low-latency |
| IaC | Terraform | Bicep | **Bicep** | Native Azure, no state file risk, direct ARM translation |
| Language (services) | Go | Python | **Python** | Faster iteration; Go only for hot-path agents |
| Sampling | OpenCensus | OTEL tail sampler | **OTEL tail** | Vendor-neutral, production-grade, maintained |

---

## 8. Capacity Model

### 8.1 Events to Resources

| Metric | Value |
|--------|-------|
| Events/minute | 1,000,000,000 |
| Events/second | 16,666,667 |
| Avg event size (compressed) | 120 bytes |
| Throughput | ~2 GB/s per region |
| Event Hubs Dedicated Units | 4 (2 primary + 2 headroom) |
| ADX nodes (D14_v2 / 16-core 128GB) | 12 per region (3 primary + 9 data) |
| AKS node pool (processing) | 20 × D8s_v5 per region |
| OTEL Collector replicas | 1 per host node (DaemonSet) + 20 gateway |

### 8.2 Cost per Million Events (Estimate)

| Component | Cost/M events |
|-----------|--------------|
| Event Hubs ingestion | $0.028 |
| ADX compute (amortized) | $0.045 |
| Blob storage (warm) | $0.003 |
| Network egress | $0.010 |
| AKS compute (processing) | $0.015 |
| **Total** | **~$0.10 / M events** |
| **At 1B/min** | **~$144,000/day** |

> Adaptive sampling at 10:1 ratio reduces cost to ~$14,400/day while preserving all anomalous flows.

---

## 9. Failure Mode Analysis

| Failure | Impact | Detection | Recovery |
|---------|--------|-----------|----------|
| Regional outage | Loss of telemetry for 1 region | Cross-region health probes | Automatic failover via Traffic Manager; data recovers from buffer |
| Event Hubs partition loss | ~1/32nd of flows dropped | Consumer lag alert | Reprocess from Event Hubs dead-letter queue |
| Telemetry storm | Queue saturation → latency spike | Consumer lag > 5min alert | Rate limit at Gateway Collector; load-shed low-priority events |
| ADX ingestion failure | Delayed hot-tier availability | ADX ingestion health metric | Replay from Event Hubs retention window |
| Processing node OOM | Stream stall | Kubernetes memory alert | HPA + bounded queue forces restart with backpressure |
| Clock skew > 1s | Incorrect event ordering | NTP monitoring alert | Monotonic offset correction in processor |
