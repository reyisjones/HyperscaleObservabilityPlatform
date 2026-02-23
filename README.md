# Hyperscale Observability Platform

[![CI](https://github.com/reyisjones/HyperscaleObservabilityPlatform/actions/workflows/ci.yml/badge.svg)](https://github.com/your-org/hyperscale-observability/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-1.28-blueviolet)](https://opentelemetry.io/)
[![Code style: ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

A globally distributed **OpenTelemetry-based observability platform** for Azure SDN, designed to process **≥ 1 billion telemetry events per minute** with near-real-time packet-loss attribution, causal graph analysis, and self-service network diagnostics.

---

## Features

- **Hyperscale ingestion** — OTEL Collector DaemonSet + Gateway with adaptive tail sampling (10% head-sample, 100% anomaly retention)
- **Per-packet tracing** — hop-by-hop journey reconstruction across the full Azure SDN fabric
- **Near-real-time loss attribution** — SDN hop traversal with LRU hop cache, confidence scoring, and blast-radius tracking
- **Causal graph analysis** — networkx DAG builder identifies root-cause fault domains across regions
- **Query API** — FastAPI service with trace, flow, loss-attribution, and SLO endpoints
- **Network debugging tooling** — 5 purpose-built tools: journey reconstruct, blast detect, fault isolate, incident replay, customer diagnose
- **Azure-native IaC** — complete Bicep templates for AKS, Event Hubs, ADX, Key Vault, Storage, and Azure Managed Grafana
- **Zero-trust security** — Managed Identity throughout; OIDC Workload Identity Federation in CI/CD; no long-lived secrets

---

## Architecture

```
┌──────────────────────────────────────────────────────────────┐
│  Telemetry Sources (Azure SDN fabric, host agents)           │
└──────────────────────────┬───────────────────────────────────┘
                           │ OTLP gRPC / HTTP
┌──────────────────────────▼───────────────────────────────────┐
│  Ingestion Layer                                             │
│  OTEL Collector DaemonSet (per-node)                         │
│    └─► OTEL Collector Gateway  ← tail sampling (10%/100%)    │
└──────────────────────────┬───────────────────────────────────┘
                           │ Azure Event Hubs (32–64 partitions/hub)
┌──────────────────────────▼───────────────────────────────────┐
│  Processing Layer (AKS + KEDA autoscale)                     │
│  Flow Correlator → Loss Attributor → Causal Graph Builder    │
└──────────────────────────┬───────────────────────────────────┘
                           │
┌──────────────────────────▼───────────────────────────────────┐
│  Storage Layer: Azure Data Explorer (ADX / Kusto)            │
│  Hot cache: 15 d  │  Warm blob: 90 d  │  Cold ADLS: 7 yr     │
└──────────────────────────┬───────────────────────────────────┘
                           │ KQL
┌──────────────────────────▼───────────────────────────────────┐
│  Query API (FastAPI 0.115)                                   │
│  /v1/traces  /v1/flows  /v1/loss-attribution  /v1/slo        │
└──────────────────────────┬───────────────────────────────────┘
                           │
┌──────────────────────────▼───────────────────────────────────┐
│  Visualization: Azure Managed Grafana + Managed Prometheus   │
└──────────────────────────────────────────────────────────────┘
```

### Technology Stack

| Layer | Technology |
|-------|-----------|
| Language | Python 3.12+ |
| API framework | FastAPI 0.115 + Uvicorn |
| Data models | Pydantic v2 |
| Messaging | Azure Event Hubs (async SDK 5.12) |
| Analytics DB | Azure Data Explorer / Kusto 4.4 |
| Cache | Redis 7 (LRU hop cache) |
| Telemetry | OpenTelemetry SDK 1.28 |
| Graph analysis | networkx 3.4 |
| IaC | Azure Bicep |
| Container orchestration | AKS + KEDA |
| CI/CD | GitHub Actions + OIDC WIF |

---

## Repository Layout

```
.
├── src/
│   ├── shared/          # Models, layered config, OTEL bootstrap, utils
│   ├── transport/       # Event Hubs async producer & consumer
│   ├── processing/      # Flow correlator, loss attributor, causal graph
│   ├── storage/         # ADX/Kusto client + KQL table schemas
│   ├── query/           # FastAPI query API (4 routers)
│   ├── ingestion/       # OTEL Collector YAML configs
│   └── tooling/         # 5 network debugging tools
├── infra/               # Bicep IaC (main.bicep + 7 modules + env params)
├── k8s/                 # Kustomize manifests (base + dev/prod overlays)
├── config/              # Layered YAML config (base / dev / prod)
├── docker/              # Dockerfiles
├── tests/
│   ├── unit/            # Fast isolated tests (~80 cases)
│   ├── integration/     # Multi-component, mocked Azure
│   └── load/            # Locust load model (3 personas)
├── docs/                # Architecture, execution plan, guides
├── .github/
│   ├── workflows/       # ci.yml, cd-dev.yml, cd-prod.yml
│   ├── ISSUE_TEMPLATE/
│   └── PULL_REQUEST_TEMPLATE.md
├── .env.example         # Safe config template – commit this, not .env
├── .editorconfig
├── .gitattributes
├── .gitignore
├── docker-compose.yml   # Local dev stack
├── pyproject.toml
├── requirements.txt
├── requirements-dev.txt
├── LICENSE
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
└── SECURITY.md
```

---

## Getting Started

### Prerequisites

- Python 3.12+
- Docker Desktop (for local stack)
- Git

### Local Setup

```bash
# 1. Clone the repository
git clone https://github.com/reyisjones/HyperscaleObservabilityPlatform.git
cd HyperscaleObservabilityPlatform

# 2. Create a virtual environment
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt -r requirements-dev.txt

# 4. Configure environment
cp .env.example .env
# Edit .env and fill in values for local development

# 5. Start the local stack
docker compose up -d

# 6. Verify the API is healthy
curl http://localhost:8080/healthz
# {"status":"ok"}
```

---

## Usage Examples

### Query recent network flows

```bash
curl "http://localhost:8080/v1/flows/?src_ip=10.0.1.5&window_minutes=15"
```

### Reconstruct a packet journey

```bash
curl "http://localhost:8080/v1/flows/packet-journey/flow-abc123"
```

### Get loss attribution for a fault domain

```bash
curl "http://localhost:8080/v1/loss-attribution/?fault_domain=eastus2-cluster-42&confidence_min=0.5"
```

### Check SLO status

```bash
curl "http://localhost:8080/v1/slo/?resource_id=my-service&window_minutes=60"
```

### Run the fault isolation tool directly

```python
from src.storage.adx.client import ADXQueryClient
from src.tooling.fault_isolate import FaultIsolateTool

client = ADXQueryClient(cluster_uri="https://...", database="observability")
tool = FaultIsolateTool(adx_client=client)
result = await tool.isolate(resource_id="eastus2-lb-99")
print(result.recommendations)
```

---

## Running Tests

```bash
# Unit tests (no Azure credentials required)
pytest tests/unit/ -v

# Integration tests (mocked Azure)
pytest tests/integration/ -v -m "not requires_azure"

# Full suite with coverage
pytest tests/unit/ tests/integration/ -m "not requires_azure" \
  --cov=src --cov-report=html --cov-fail-under=80

# Load tests (requires running API)
locust -f tests/load/locustfile.py --host http://localhost:8080
```

---

## Deploying to Azure

See [docs/DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md) for the full step-by-step guide.

```bash
# Preview changes
az deployment sub what-if \
  --location eastus2 \
  --template-file infra/main.bicep \
  --parameters infra/environments/dev.bicepparam

# Deploy
az deployment sub create \
  --location eastus2 \
  --template-file infra/main.bicep \
  --parameters infra/environments/dev.bicepparam
```

---

## Configuration

All configuration is layered: `config/base.yaml` → `config/{env}.yaml` → `OBS_*` environment variables (highest precedence).

Copy `.env.example` → `.env` and fill in values. Key variables:

| Variable | Description |
|----------|-------------|
| `OBS_EVENT_HUBS_CONNECTION_STRING` | Azure Event Hubs connection string |
| `OBS_ADX_CLUSTER_URI` | ADX cluster URI |
| `OBS_REDIS_HOST` | Redis host (default: `localhost`) |
| `OBS_OTLP_ENDPOINT` | OTLP gRPC endpoint for self-telemetry |
| `OBS_ENV` | Environment name (`dev` / `staging` / `prod`) |

---

## Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

Quick steps:
1. Fork the repository: [github.com/reyisjones/HyperscaleObservabilityPlatform](https://github.com/reyisjones/HyperscaleObservabilityPlatform)
2. Create a feature branch: `git checkout -b feat/your-feature`
3. Commit using [Conventional Commits](https://www.conventionalcommits.org/)
4. Push and open a PR against `main`

---

## Security

Please **do not** open a public issue for security vulnerabilities. Read [SECURITY.md](SECURITY.md) for responsible disclosure guidelines.

---

## Documentation

| Document | Description |
|----------|-------------|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System design, C4 diagrams, capacity model |
| [docs/EXECUTION_PLAN.md](docs/EXECUTION_PLAN.md) | Phased delivery plan with risk register |
| [docs/DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md) | Step-by-step Azure deployment |
| [docs/TESTING_STRATEGY.md](docs/TESTING_STRATEGY.md) | Test coverage audit, load model, risk areas |
| [docs/OPERATIONAL_READINESS.md](docs/OPERATIONAL_READINESS.md) | Alerts, runbooks, on-call escalation |

---

## License

This project is licensed under the [MIT License](LICENSE).
