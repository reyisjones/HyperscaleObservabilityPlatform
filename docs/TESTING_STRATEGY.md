# Testing Strategy & Audit Report

## 1. Strategy Overview

The platform uses a four-tier testing approach:

| Tier | Tool | Scope | Trigger |
|------|------|-------|---------|
| Unit | `pytest` | Individual classes/functions isolated (mocks for I/O) | Every PR |
| Integration | `pytest` | Multi-component flows, no live Azure | Main branch |
| Load | `locust` | Throughput and latency under realistic volume | Release gates |
| Live Smoke | `pytest -m requires_azure` | Real Azure endpoints post-deploy | Post-deploy |

Target overall coverage: **≥ 85%** (line coverage).

---

## 2. Test Organization

```
tests/
├── conftest.py                  # Shared fixtures, model factories
├── unit/
│   ├── test_shared.py           # Helpers, models, config (21 tests)
│   ├── test_transport.py        # PartitionStrategy, producer (10 tests)
│   ├── test_processing.py       # Correlator, attributor, graph (20 tests)
│   ├── test_query.py            # FastAPI routers with mock ADX (13 tests)
│   └── test_tooling.py          # 5 tooling classes (15 tests)
├── integration/
│   └── test_e2e_pipeline.py     # End-to-end scenarios (6 tests)
└── load/
    └── locustfile.py            # 3-persona load model
```

**Total test count:** ~85 tests (unit + integration)

---

## 3. Coverage by Layer

### Shared Library (`src/shared/`)
- **Models** (`telemetry.py`): All Pydantic models validated, field validators tested, computed properties (`loss_rate`, `total_latency_us`, `breach_risk`) covered.
- **Config** (`loader.py`): Deep merge, env overrides (`OBS_` prefix), lru_cache singleton, `reload_config()` bypass.
- **Utils** (`helpers.py`): FNV1a hash distribution, XOR-symmetric flow partitioning, edge cases (empty strings, single-element lists).

### Transport (`src/transport/`)
- **PartitionStrategy**: 32-partition bucketing, flow/trace/metric/control routing, bidirectional symmetry guarantee.
- **EventHubsProducer**: Queue backpressure (`max_queue_size`), background flush task lifecycle, retry metrics.

### Processing (`src/processing/`)
- **FlowCorrelator**: Window TTL expiry, window eviction loop, correlation emission with `has_loss` flag.
- **LRUHopCache**: Eviction at capacity boundary (O(1) LRU), concurrent put/get under `asyncio.Lock`, TTL-based miss.
- **LossAttributor**: SDN hop traversal order, multi-tier confidence score, blast radius accumulation across fault domains.
- **CausalGraphBuilder**: Root cause selection (highest in-degree-0 node), serialization to `CausalGraph` model, graph reset.

### Storage (`src/storage/`)
- ADX client tested via mock `KustoClient`; query projection and KQL construction verified indirectly through router tests.

### Query API (`src/query/`)
- Health endpoints (`/healthz`, `/readyz`).
- All four routers: traces, flows, loss attribution, SLO.
- 404 responses for missing resources.
- Mock ADX responses via `conftest.py` fixture.

### Tooling (`src/tooling/`)
- All five tools tested with mock ADX: `JourneyReconstructTool`, `BlastDetectTool`, `FaultIsolateTool`, `IncidentReplayTool`, `CustomerDiagnoseTool`.
- Risk threshold boundaries (LOW/MEDIUM/HIGH/CRITICAL) exercised.

---

## 4. Integration Scenarios

| Scenario | Description | Pass Criteria |
|----------|-------------|---------------|
| E2E normal flow | 100 flows → correlate → attribute → graph | 0 attribution errors |
| E2E lossy flow | 10% synthetic loss injected | ≥ 1 attribution event with confidence ≥ 0.5 |
| Blast radius | 50 flows to same fault domain | Blast set size == 50 |
| Cache eviction | Fill LRU cache to capacity + 1 | Size stays at `max_size` |
| Producer throughput | 10,000 events enqueued | Completes in < 5 seconds |
| Cache throughput | 100,000 puts | Completes in < 3 seconds |

---

## 5. Load Test Model (`tests/load/locustfile.py`)

Three user personas, weights summing to 100:

| Persona | Weight | Tasks |
|---------|--------|-------|
| `ReadHeavyUser` | 50 | GET flows (60%), GET traces (30%), health check (10%) |
| `DebugUser` | 20 | Journey reconstruct (50%), fault isolate (30%), blast detect (20%) |
| `CustomerUser` | 30 | Customer diagnose (70%), SLO status (30%) |

**Target thresholds (production):**
- p99 latency < 500 ms for all read endpoints
- p99 latency < 2 s for diagnostic tools
- 0 failures under 500 concurrent users

---

## 6. Risk Areas & Recommendations

| Risk | Severity | Mitigation |
|------|----------|------------|
| ADX KQL injection | High | All queries use parameterized KQL with `ClientRequestProperties` |
| Event Hub producer starvation | Medium | `asyncio.QueueFull` tested; monitor `obs.transport.queue_depth` |
| LRU cache race condition | Medium | `asyncio.Lock` on all mutations; tested with concurrent coroutines |
| Attribution false negatives | Medium | Test with synthetic trace-correlated loss >1% to verify detection |
| Tail-sampling data loss | Low | 100% anomaly capture; full traces available for losses >threshold |

---

## 7. CI Integration

Tests run in two stages on every PR:
1. `pytest tests/unit/` — fast, < 2 minutes
2. `pytest tests/integration/ -m "not requires_azure"` — mock-only, < 5 minutes

Coverage report uploaded to Codecov; PRs blocked if coverage drops below 80%.
