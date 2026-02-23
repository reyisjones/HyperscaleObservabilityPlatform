# Deployment Guide

## Prerequisites

| Tool | Version | Purpose |
|------|---------|---------|
| Azure CLI | ≥ 2.65 | Subscription/resource management |
| Bicep CLI | ≥ 0.31 | IaC compilation |
| kubectl | ≥ 1.31 | Kubernetes deployments |
| Helm | ≥ 3.16 | (optional) Helm releases |
| Docker | ≥ 27 | Container image building |
| Python | ≥ 3.12 | Local development/testing |

---

## 1. Authenticate with Azure

```bash
az login
az account set --subscription <SUBSCRIPTION_ID>
```

---

## 2. Deploy Infrastructure (Bicep)

### 2a. Validate first (what-if)

```bash
az deployment sub what-if \
  --location eastus2 \
  --template-file infra/main.bicep \
  --parameters infra/environments/dev.bicepparam
```

Review the planned changes before proceeding.

### 2b. Deploy

```bash
az deployment sub create \
  --location eastus2 \
  --template-file infra/main.bicep \
  --parameters infra/environments/dev.bicepparam \
  --name obs-dev-$(git rev-parse --short HEAD)
```

### 2c. Capture outputs

```bash
RG=$(az deployment sub show -n obs-dev-<SHA> --query properties.outputs.resourceGroupName.value -o tsv)
AKS=$(az deployment sub show -n obs-dev-<SHA> --query properties.outputs.aksClusterName.value -o tsv)
ADX_URI=$(az deployment sub show -n obs-dev-<SHA> --query properties.outputs.adxClusterUri.value -o tsv)
```

---

## 3. Initialize ADX Schemas

```bash
# Install the Azure CLI ADX extension
az extension add --name kusto

# Run schema creation KQL script
python - <<'EOF'
import asyncio
from src.storage.adx.schemas.tables import ADX_TABLES

# Print all schema creation commands
for name, kql in ADX_TABLES.items():
    print(f"--- {name} ---")
    print(kql)
    print()
EOF
```

Use the Kusto Explorer or `az kusto` to run the output KQL against your ADX `observability` database.

---

## 4. Configure Secrets in Key Vault

```bash
KV=$(az deployment sub show -n obs-dev-<SHA> --query properties.outputs.keyVaultName.value -o tsv)

# Event Hubs connection string
az keyvault secret set --vault-name $KV \
  --name eventhubs-connection-string \
  --value "<EH_CONNECTION_STRING>"

# Redis auth (if using Azure Cache for Redis)
az keyvault secret set --vault-name $KV \
  --name redis-password \
  --value "<REDIS_PASSWORD>"
```

---

## 5. Build & Push Container Images

```bash
ACR_NAME="<your_acr_name>"
IMAGE_TAG=$(git rev-parse --short HEAD)

az acr login --name $ACR_NAME

docker build -f docker/query-api.Dockerfile \
  -t ${ACR_NAME}.azurecr.io/query-api:${IMAGE_TAG} .

docker push ${ACR_NAME}.azurecr.io/query-api:${IMAGE_TAG}
```

---

## 6. Configure AKS & Deploy Manifests

```bash
az aks get-credentials --resource-group $RG --name $AKS

# Patch image tag in kustomization
cd k8s/overlays/dev
kustomize edit set image placeholder/query-api=${ACR_NAME}.azurecr.io/query-api:${IMAGE_TAG}

# Apply
kubectl apply -k k8s/overlays/dev

# Wait for rollout
kubectl rollout status deployment/query-api -n observability --timeout=5m
```

---

## 7. Verify Deployment

```bash
# Health check
ENDPOINT=$(kubectl get svc query-api -n observability \
  -o jsonpath='{.status.loadBalancer.ingress[0].ip}')

curl http://${ENDPOINT}:8080/healthz
# Expected: {"status":"ok"}

curl http://${ENDPOINT}:8080/readyz
# Expected: {"status":"ready","adx":"ok"}
```

---

## 8. Local Development (Docker Compose)

```bash
# Start local stack (Redis, Azurite, OTEL Collector, Query API, Grafana)
docker compose up -d

# Verify
curl http://localhost:8080/healthz

# Stream logs
docker compose logs -f query-api

# Tear down
docker compose down -v
```

---

## 9. Environment Promotion

| Stage | Branch/Trigger | Parameter File |
|-------|---------------|----------------|
| dev | push to `develop` | `dev.bicepparam` |
| staging | manual / tag | `staging.bicepparam` |
| prod | tag `v*.*.*` + approval | `prod.bicepparam` |

Production deployments require:
1. GitHub Environment `production` approval by ≥ 2 reviewers.
2. Pipeline smoke test to pass.
3. `DEPLOY` confirmation in manual dispatch.
