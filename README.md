# HASH Knowledge Graph — GKE Deployment Runbook

Self-hosted [HASH](https://hash.ai) knowledge graph on Google Kubernetes Engine พร้อม RAG integration ผ่าน Anthropic Claude

---

## Architecture

```
Browser → hash-frontend (Next.js :80)
            ↓ proxy /auth/, /graphql
          hash-api (Node.js GraphQL :5001)
            ↓
          hash-graph (Rust :4000) ←→ PostgreSQL
            ↓
          hash-kratos (Auth :4433)
          hash-hydra  (OAuth2 :4444)

RAG Pipeline:
  hash-rag-bridge (FastAPI :8000)
    → PostgreSQL (entity data)
    → Anthropic Claude (inference)
```

---

## Cluster Info

| Key | Value |
|-----|-------|
| Project | sre-lab-493007 |
| Cluster | sre-lab-cluster |
| Zone | asia-southeast1-c |
| Node Pool | default-pool |
| Namespace | ai-platform |

---

## External IPs

| Service | IP | Port |
|---------|-----|------|
| hash-frontend | 34.87.143.192 | 80 |
| hash-api | 34.177.100.199 | 5001 |
| hash-kratos-public | 34.126.94.86 | 4433 |
| hash-rag-bridge | 34.143.132.110 | 8000 |

**Windows hosts file** (`C:\Windows\System32\drivers\etc\hosts`):
```
34.87.143.192    hash-frontend
34.177.100.199   hash-api
34.126.94.86     hash-kratos-public
```

---

## Scale Up (เริ่มใช้งาน)

```bash
# 1. Scale up (Windows PowerShell)
gcloud container clusters resize sre-lab-cluster \
  --node-pool=default-pool --num-nodes=3 \
  --zone=asia-southeast1-c

# 2. Get credentials (WSL)
gcloud container clusters get-credentials sre-lab-cluster \
  --zone=asia-southeast1-c --project=sre-lab-493007

# 3. รอ nodes
kubectl get nodes -w

# 4. ตรวจสอบ pods
kubectl get pods -n ai-platform
```

---

## Scale Down (ประหยัด cost)

```bash
gcloud container clusters resize sre-lab-cluster \
  --node-pool=default-pool --num-nodes=0 \
  --zone=asia-southeast1-c
```

---

## Smoke Test

```bash
# ทดสอบทุก component
kubectl exec -n ai-platform deployment/hash-api -- curl -s http://hash-graph:4000/health
kubectl exec -n ai-platform deployment/hash-api -- curl -s -o /dev/null -w "%{http_code}" -X POST http://localhost:5001/graphql -H "Content-Type: application/json" -d '{"query":"{__typename}"}'
curl -s http://34.143.132.110:8000/health
kubectl exec -n ai-platform deployment/hash-api -- curl -s http://hash-kratos-public:4433/health/ready
kubectl exec -n ai-platform hash-redis-master-0 -- redis-cli ping
```

---

## RAG Query API

```bash
# Query สินค้าจาก knowledge graph
curl -s http://34.143.132.110:8000/query \
  -H "Content-Type: application/json" \
  -d '{"question": "สินค้า Electronics ราคาต่ำกว่า 15000 มีอะไรบ้าง?"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['answer'])"

# ดู context ที่ใช้
curl -s http://34.143.132.110:8000/context | python3 -m json.tool
```

---

## Key Files

| Path | คำอธิบาย |
|------|---------|
| `k8s/hash-graph/deployment.yaml` | Rust graph API + type-fetcher sidecar |
| `k8s/hash-api/deployment.yaml` | Node.js GraphQL API |
| `k8s/hash-frontend/deployment.yaml` | Next.js frontend |
| `k8s/kratos/values.yaml` | Ory Kratos auth config |
| `k8s/rag-bridge/deployment.yaml` | RAG Bridge service |
| `rag-bridge/main.py` | RAG Bridge source code |
| `rag-bridge/Dockerfile` | RAG Bridge container |

---

## Docker Images

| Image | Registry |
|-------|----------|
| hash-graph | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-graph:latest |
| hash-api | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-api:latest |
| hash-frontend | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-frontend:latest |
| hash-rag-bridge | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-rag-bridge:latest |

---

## Rebuild Images

```bash
# RAG Bridge (เร็ว ~3s)
cd ~/lodash-work/hash-knowledge-graph/rag-bridge
docker build -t asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-rag-bridge:latest .
docker push asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-rag-bridge:latest
kubectl rollout restart deployment/hash-rag-bridge -n ai-platform

# Frontend (นาน ~8 นาที)
cd ~/lodash-work/hash-knowledge-graph/hash
GITHUB_TOKEN="" docker build \
  --secret id=GITHUB_TOKEN,env=GITHUB_TOKEN \
  -f infra/docker/frontend/prod/Dockerfile \
  -t asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-frontend:latest .
```

---

## Monitoring

```bash
# Port-forward Grafana
kubectl port-forward svc/prometheus-grafana -n monitoring 3000:80 --address 0.0.0.0

# เปิด http://localhost:3000
# Dashboard: Kubernetes / Compute Resources / Namespace (Pods) → namespace: ai-platform
```

---

## Inventory Schema (Entity Types)

| Entity Type | Properties | Links |
|-------------|-----------|-------|
| Category | Name, Description | Has Parent → Category |
| Supplier | Name, Description, Email | — |
| Product | Name, Description, Brand, SKU, Price, Quantity | Belongs To → Category, Supplied By → Supplier |

---

## Docker Auth (WSL)

```bash
# ถ้า push ไม่ได้ (auth expired)
powershell.exe -Command "gcloud auth print-access-token" | tr -d '\r' | \
  docker login -u oauth2accesstoken --password-stdin asia-southeast1-docker.pkg.dev
```
