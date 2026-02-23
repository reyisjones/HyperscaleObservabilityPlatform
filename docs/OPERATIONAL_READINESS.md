# Operational Readiness Checklist

## Definition of Ready for Production

A deployment is considered operationally ready when **all** items below are checked.

---

## 1. Infrastructure

- [ ] Bicep `what-if` reviewed and approved for all changed resources
- [ ] ADX cluster in 3 availability zones, soft-delete enabled (P90D)
- [ ] Event Hubs namespace: Premium tier, zone redundant, TLS 1.2+
- [ ] AKS node pools: auto-scale enabled, max surge 25%
- [ ] Key Vault purge protection enabled, RBAC-only access
- [ ] Private endpoints configured for Event Hubs, ADX, Storage, Key Vault
- [ ] Public network access disabled for all PaaS resources in prod
- [ ] NSG rules reviewed — inbound deny-all as final rule

---

## 2. Security

- [ ] OIDC Workload Identity Federation configured (no long-lived secrets in CI)
- [ ] Managed Identities used for all Azure-to-Azure authentication
- [ ] Azure Defender for Containers enabled on AKS
- [ ] Container images scanned for CVEs (severity HIGH/CRITICAL = block)
- [ ] All pods run as non-root with `readOnlyRootFilesystem: true`
- [ ] Pod Security Standards: `restricted` profile on `observability` namespace
- [ ] Network Policies: deny-all default, explicit allow rules only
- [ ] Secret rotation: Key Vault CSI driver set to 2-minute poll

---

## 3. Observability

- [ ] OTEL Collector DaemonSet running on all nodes
- [ ] Gateway Collector Deployment ≥ 3 replicas, KEDA scaler configured
- [ ] Azure Managed Prometheus scraping `otel-collector-gateway:9090`
- [ ] Grafana dashboards imported: Platform Overview, Loss Attribution, SLO Status
- [ ] Alert rules configured (see thresholds below)
- [ ] Log Analytics workspace receiving collector and AKS logs
- [ ] ADX continuous export to cold storage configured

---

## 4. Alert Thresholds

| Alert | Condition | Severity | PagerDuty |
|-------|-----------|----------|-----------|
| High packet loss | loss_rate > 5% for 5 min | P1 | Yes |
| SLO breach risk | breach_risk = HIGH for any region | P1 | Yes |
| Attribution confidence low | avg confidence < 0.4 for 15 min | P2 | Yes |
| Event Hub lag | consumer lag > 100,000 msgs | P2 | Yes |
| Query API p99 > 2s | 5-minute window | P2 | Yes |
| ADX query timeout rate > 1% | 15-minute window | P3 | No |
| Pod restart > 3 in 10 min | Any pod in observability namespace | P2 | Yes |

---

## 5. Runbooks

### RB-01: High Packet Loss Alert

1. Open Grafana → Loss Attribution dashboard
2. Identify `fault_domain` with highest loss rate
3. Run `FaultIsolateTool.isolate(resource_id)` via tooling CLI
4. Review recommendations (SLB vip recycle, host vswitch reset, etc.)
5. If blast radius > 10,000 flows: escalate to Azure SDN team immediately
6. Create incident record with causal graph snapshot

### RB-02: Event Hub Consumer Lag

1. Check KEDA ScaledObject: `kubectl get scaledobject otel-gateway-scaler -n observability`
2. If not scaling: verify KEDA operator is running, check metrics API
3. Increase `maxReplicaCount` temporarily if backpressure persists
4. Check Event Hub namespace throttling in Azure Portal metrics
5. If lag still growing after 15 min: trigger incident replay to determine data loss window

### RB-03: ADX Query Timeouts

1. Check ADX cluster metrics (CPU, ingestion queue depth)
2. Review hot cache hit ratio — if < 50%, extend `hotCachePeriod`
3. Identify slow queries via `.show queries | where Duration > 30s`
4. Kill long-running queries: `.cancel query <client_activity_id>`
5. Consider increasing node count via Bicep parameter update

### RB-04: Pod CrashLoopBackOff

1. `kubectl logs <pod> -n observability --previous`
2. Check Key Vault CSI mount: `kubectl describe pod <pod> -n observability`
3. Verify Managed Identity federation: check OIDC token projection
4. Roll back to previous image if code change caused crash

---

## 6. Capacity Model (Reference)

| Scale | Events/min | ADX nodes | EH CUs | AKS Processing nodes | Est. cost/day |
|-------|-----------|-----------|--------|----------------------|---------------|
| Dev | 10M | 2 | 1 | 3 | ~$50 |
| Staging | 100M | 4 | 2 | 8 | ~$500 |
| Prod (current) | 1B | 12 | 4 | 20 | ~$14,400 |
| Prod (max) | 5B | 20 | 8 | 50 | ~$45,000 |

Cost assumes 10:1 tail sampling ratio in production.

---

## 7. On-Call Escalation Path

```
L1: Platform On-Call Engineer (paged via PagerDuty)
  └─ Unresolved after 30 min → L2: Platform Tech Lead
       └─ Unresolved after 60 min → L3: Azure SDN Team + VP Engineering
```

Incident Severity:
- **P1** (< 5 min response): Production data loss, complete service outage
- **P2** (< 30 min response): Degraded accuracy, partial outage, SLO breach
- **P3** (< 4 hr response): Performance degradation, non-critical alert
