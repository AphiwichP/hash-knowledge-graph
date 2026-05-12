# HASH Knowledge Graph — Kubernetes Manifests

## Deploy Order

```bash
# 1. Secrets & ConfigMap
kubectl apply -f secrets.yaml -n ai-platform

# 2. PostgreSQL (bitnami)
helm repo add bitnami https://charts.bitnami.com/bitnami
helm install hash-postgres bitnami/postgresql -n ai-platform -f postgres/values.yaml

# 3. Redis (bitnami)
helm install hash-redis bitnami/redis -n ai-platform -f redis/values.yaml

# 4. Kratos (ory)
helm repo add ory https://k8s.ory.sh/helm/charts
helm install hash-kratos ory/kratos -n ai-platform -f kratos/values.yaml

# 5. Temporal
helm repo add temporal https://go.temporal.io/helm-charts
helm install hash-temporal temporal/temporal -n ai-platform -f temporal/values.yaml

# 6. HASH App (ต้อง build images ก่อน — Step 10.4)
kubectl apply -f hash-graph/deployment.yaml
kubectl apply -f hash-api/deployment.yaml
kubectl apply -f hash-frontend/deployment.yaml
```

## Services & Ports

| Service | Internal DNS | Port |
|---------|-------------|------|
| PostgreSQL | hash-postgres-postgresql | 5432 |
| Redis | hash-redis-master | 6379 |
| Kratos Public | hash-kratos-public | 4433 |
| Kratos Admin | hash-kratos-admin | 4434 |
| Temporal Frontend | hash-temporal-frontend | 7233 |
| Temporal UI | hash-temporal-web | 8080 |
| hash-graph REST | hash-graph | 4000 |
| hash-graph Admin | hash-graph | 4001 |
| hash-api | hash-api | 5001 |
| hash-frontend | hash-frontend (LoadBalancer) | 80 |
