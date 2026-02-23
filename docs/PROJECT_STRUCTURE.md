# Project Structure Guide

**Version:** 1.0 | **Date:** 2026-02-22

---

## Repository Layout

```
AI_NetworkTools/
├── docs/                          # All documentation
│   ├── EXECUTION_PLAN.md
│   ├── ARCHITECTURE.md
│   ├── PROJECT_STRUCTURE.md       (this file)
│   ├── TESTING_STRATEGY.md
│   ├── DEPLOYMENT_GUIDE.md
│   └── OPERATIONAL_READINESS.md
│
├── src/                           # Application source code
│   ├── shared/                    # Shared libraries & models
│   │   ├── models/                # Pydantic data models
│   │   ├── config/                # Config loader
│   │   ├── telemetry/             # OTEL SDK setup
│   │   └── utils/                 # Common utilities
│   │
│   ├── ingestion/                 # OTEL Collector configuration
│   │   ├── collector/
│   │   │   ├── daemonset.yaml     # DaemonSet collector config
│   │   │   ├── gateway.yaml       # Gateway collector config
│   │   │   └── sampling.yaml      # Tail sampling policies
│   │   └── agent/                 # Custom eBPF agent (Go)
│   │       ├── main.go
│   │       ├── ebpf/
│   │       └── Dockerfile
│   │
│   ├── transport/                 # Event Hubs producer/consumer
│   │   ├── producer.py
│   │   ├── consumer.py
│   │   ├── partition_strategy.py
│   │   └── schema_registry.py
│   │
│   ├── processing/                # Stream processing services
│   │   ├── flow_correlator/
│   │   │   ├── main.py
│   │   │   ├── correlator.py
│   │   │   └── Dockerfile
│   │   ├── loss_attributor/
│   │   │   ├── main.py
│   │   │   ├── attributor.py
│   │   │   ├── hop_cache.py
│   │   │   └── Dockerfile
│   │   ├── causal_graph/
│   │   │   ├── main.py
│   │   │   ├── graph_builder.py
│   │   │   └── Dockerfile
│   │   └── metric_aggregator/
│   │       ├── main.py
│   │       ├── aggregator.py
│   │       └── Dockerfile
│   │
│   ├── storage/                   # Storage abstractions
│   │   ├── adx/
│   │   │   ├── client.py
│   │   │   ├── ingest.py
│   │   │   └── schemas/           # KQL table schemas (.kql files)
│   │   ├── blob/
│   │   │   ├── client.py
│   │   │   └── parquet_writer.py
│   │   └── cold/
│   │       └── adls_client.py
│   │
│   ├── query/                     # Query & API layer
│   │   ├── api/
│   │   │   ├── main.py            # FastAPI entrypoint
│   │   │   ├── routers/
│   │   │   │   ├── traces.py
│   │   │   │   ├── flows.py
│   │   │   │   ├── loss.py
│   │   │   │   └── slo.py
│   │   │   ├── graphql/
│   │   │   │   └── schema.py
│   │   │   └── Dockerfile
│   │   └── dashboards/            # Grafana dashboard JSON
│   │       ├── overview.json
│   │       ├── packet-journey.json
│   │       └── slo-impact.json
│   │
│   └── tooling/                   # Network debugging tools
│       ├── journey_reconstruct.py
│       ├── blast_detect.py
│       ├── fault_isolate.py
│       ├── incident_replay.py
│       └── customer_diagnose.py
│
├── tests/                         # All tests
│   ├── unit/
│   │   ├── test_transport.py
│   │   ├── test_processing.py
│   │   ├── test_storage.py
│   │   ├── test_query.py
│   │   └── test_tooling.py
│   ├── integration/
│   │   ├── test_e2e_pipeline.py
│   │   ├── test_adx_ingestion.py
│   │   └── test_loss_attribution.py
│   ├── load/
│   │   ├── locustfile.py          # Load test (Locust)
│   │   └── k6_script.js           # k6 throughput test
│   └── conftest.py
│
├── infra/                         # Infrastructure as Code (Bicep)
│   ├── modules/
│   │   ├── aks.bicep
│   │   ├── eventhubs.bicep
│   │   ├── adx.bicep
│   │   ├── storage.bicep
│   │   ├── keyvault.bicep
│   │   ├── network.bicep
│   │   └── monitoring.bicep
│   ├── environments/
│   │   ├── dev.bicepparam
│   │   ├── staging.bicepparam
│   │   └── prod.bicepparam
│   └── main.bicep                 # Root deployment template
│
├── k8s/                           # Kubernetes manifests
│   ├── base/                      # Kustomize base
│   │   ├── collector-daemonset.yaml
│   │   ├── gateway-deployment.yaml
│   │   ├── processing-deployments.yaml
│   │   ├── query-api-deployment.yaml
│   │   └── kustomization.yaml
│   └── overlays/
│       ├── dev/
│       ├── staging/
│       └── prod/
│
├── .github/
│   └── workflows/
│       ├── ci.yml                 # Build, test, lint
│       ├── cd-dev.yml             # Deploy to dev
│       ├── cd-staging.yml         # Deploy to staging
│       └── cd-prod.yml            # Deploy to production (manual gate)
│
├── config/
│   ├── base.yaml                  # Base configuration
│   ├── dev.yaml
│   ├── staging.yaml
│   └── prod.yaml
│
├── scripts/
│   ├── setup-local.ps1            # Local dev environment setup
│   ├── run-tests.ps1              # Test runner
│   └── load-test.ps1              # Load test runner
│
├── docker-compose.yml             # Local dev stack
├── pyproject.toml                 # Python project config
├── requirements.txt               # Python dependencies
├── requirements-dev.txt           # Dev/test dependencies
└── README.md                      # Project README
```

---

## Component Responsibility Matrix

| Component | Owns | Consumes | Publishes |
|-----------|------|----------|-----------|
| OTEL DaemonSet | Raw telemetry collection | Host kernel / app metrics | OTLP to Gateway |
| Gateway Collector | Batching, sampling | OTLP from DaemonSets | AMQP to Event Hubs |
| FlowCorrelator | Span joins by TraceID | Event Hubs `traces-raw` | Event Hubs `network-flows` |
| LossAttributor | Loss detection | Event Hubs `network-flows` | Event Hubs `control-signals`, ADX |
| CausalGraphBuilder | DAG construction | LossAttributor output | ADX `CausalGraphs` table |
| MetricAggregator | Pre-aggregation | Event Hubs `metrics-raw` | ADX `Metrics` table |
| ADX Connector | Continuous ingestion | Event Hubs (all topics) | ADX tables |
| Query API | Request handling | ADX, Blob, Redis | HTTP/GraphQL responses |
| Network Tooling | Diagnostics | Query API | Reports / alerts |

---

## Configuration Strategy

Configuration is layered (last wins):

```
base.yaml (committed defaults)
  └── {env}.yaml (environment overrides)
        └── Environment Variables (runtime secrets, Azure Key Vault refs)
```

All secrets are **Azure Key Vault references** injected via:
- AKS Workload Identity + Key Vault CSI driver
- GitHub Actions OIDC (Workload Identity Federation) — no long-lived keys

---

## Scalability Design Principles

1. **Stateless by default** – all processors are horizontally scalable via KEDA consumers
2. **Backpressure propagation** – bounded queues at every layer; explicit drop + metric
3. **Partition affinity** – consistent hash routing ensures related events hit same processor
4. **Cell-based isolation** – each AZ gets independent processor pool; failure stays in cell
