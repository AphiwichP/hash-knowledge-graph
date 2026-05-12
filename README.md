# HASH Knowledge Graph — GKE Deployment Runbook.

Self-hosted [HASH](https://hash.ai) knowledge graph on Google Kubernetes Engine พร้อม RAG integration ผ่าน Anthropic Claude

---

## Architecture

```
Browser → hash-frontend (Next.js :80)
            ↓ proxy /auth/, /graphql
          hash-api (Node.js GraphQL :5001)
            ↓
          hash-graph (Rust :4000) ←→ PostgreSQL
          hash-kratos  (Auth :4433)
          hash-hydra   (OAuth2 :4444)
          hash-redis   (Cache :6379)
          hash-temporal (Workflow :7233)

RAG Pipeline:
  hash-rag-bridge (FastAPI :8000)
    → PostgreSQL (entity data)
    → Anthropic Claude Haiku (inference)
```

---

## Cluster Info

| Key | Value |
|-----|-------|
| Project | sre-lab-493007 |
| Cluster | sre-lab-cluster |
| Zone | asia-southeast1-c |
| Node Pool | default-pool (3 nodes) |
| Namespace | ai-platform |

---

## Step 1 — Scale Up Cluster

```powershell
# Windows PowerShell
gcloud container clusters resize sre-lab-cluster `
  --node-pool=default-pool --num-nodes=3 `
  --zone=asia-southeast1-c
```

```bash
# WSL — Get credentials
gcloud container clusters get-credentials sre-lab-cluster \
  --zone=asia-southeast1-c --project=sre-lab-493007

# รอ nodes Ready
kubectl get nodes -w
```

<!-- 📸 รูปแนะนำ: screenshot ผลลัพธ์ `kubectl get nodes` แสดง 3 nodes STATUS=Ready -->

---

## Step 2 — Create Namespace และ Secrets

```bash
kubectl create namespace ai-platform

kubectl apply -f k8s/secrets.yaml
```

**k8s/secrets.yaml** ต้องมี keys:
- `HASH_GRAPH_PG_USER` / `HASH_GRAPH_PG_PASSWORD`
- `HASH_HYDRA_PG_USER` / `HASH_HYDRA_PG_PASSWORD`
- `HASH_KRATOS_PG_USER` / `HASH_KRATOS_PG_PASSWORD`
- `KRATOS_API_KEY`
- `HASH_VAULT_ROOT_TOKEN`

---

## Step 3 — Deploy PostgreSQL

```bash
helm repo add bitnami https://charts.bitnami.com/bitnami

helm install hash-postgres bitnami/postgresql \
  -n ai-platform \
  --set global.postgresql.auth.postgresPassword=postgres \
  --set primary.persistence.storageClass=standard-rwo \
  --set primary.persistence.size=10Gi

# รอ pod Running
kubectl get pods -n ai-platform -l app.kubernetes.io/name=postgresql -w
```

สร้าง databases ที่จำเป็น:

```bash
kubectl exec -n ai-platform hash-postgres-postgresql-0 -- \
  bash -c "PGPASSWORD=postgres psql -U postgres -c \
  'CREATE DATABASE kratos; CREATE DATABASE hydra; CREATE DATABASE graph;'"

# สร้าง extension สำหรับ Hydra
kubectl exec -n ai-platform hash-postgres-postgresql-0 -- \
  bash -c "PGPASSWORD=postgres psql -U postgres -d hydra -c \
  'CREATE EXTENSION IF NOT EXISTS \"uuid-ossp\";'"
```

---

## Step 4 — Deploy Redis

```bash
helm install hash-redis bitnami/redis \
  -n ai-platform \
  --set auth.enabled=false \
  --set master.persistence.storageClass=standard-rwo

kubectl get pods -n ai-platform -l app.kubernetes.io/name=redis -w
```

---

## Step 5 — Deploy Ory Kratos (Auth)

```bash
helm repo add ory https://k8s.ory.sh/helm/charts

helm install hash-kratos ory/kratos \
  -n ai-platform \
  -f k8s/kratos/values.yaml

kubectl get pods -n ai-platform -l app.kubernetes.io/name=kratos -w
```

---

## Step 6 — Deploy Ory Hydra (OAuth2)

```bash
helm install hash-hydra ory/hydra \
  -n ai-platform \
  -f k8s/hydra/values.yaml

kubectl get pods -n ai-platform -l app.kubernetes.io/name=hydra -w
```

---

## Step 7 — Deploy Temporal (Workflow Engine)

```bash
helm repo add temporal https://temporal-helm-charts.storage.googleapis.com

helm install hash-temporal temporal/temporal \
  -n ai-platform \
  --set server.replicaCount=1 \
  --set cassandra.config.cluster_size=1 \
  --set elasticsearch.enabled=false \
  --set prometheus.enabled=false \
  --set grafana.enabled=false

kubectl get pods -n ai-platform -l app.kubernetes.io/name=temporal -w
```

---

## Step 8 — Build Docker Images

ต้องรันจาก root ของ HASH source code (`hash/`)

### 8.1 Authenticate Docker

```bash
powershell.exe -Command "gcloud auth print-access-token" | tr -d '\r' | \
  docker login -u oauth2accesstoken --password-stdin \
  asia-southeast1-docker.pkg.dev
```

### 8.2 Build hash-graph (Rust)

```bash
cd ~/lodash-work/hash-knowledge-graph/hash

docker build \
  -f apps/hash-graph/docker/Dockerfile.prebuilt \
  -t asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-graph:latest \
  .

docker push asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-graph:latest
```

### 8.3 Build hash-api (Node.js)

```bash
docker build \
  -f infra/docker/api/prod/Dockerfile \
  -t asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-api:latest \
  .

docker push asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-api:latest
```

### 8.4 Build hash-frontend (Next.js)

```bash
GITHUB_TOKEN="" docker build \
  --secret id=GITHUB_TOKEN,env=GITHUB_TOKEN \
  --build-arg API_ORIGIN=http://hash-frontend \
  --build-arg FRONTEND_URL=http://hash-frontend \
  --build-arg KRATOS_PUBLIC_URL=http://hash-kratos-public:4433 \
  -f infra/docker/frontend/prod/Dockerfile \
  -t asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-frontend:latest \
  .

docker push asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-frontend:latest
```

> build นานประมาณ 20-40 นาที (ครั้งแรก) หรือ 7-10 นาที (มี cache)

---

## Step 9 — Deploy HASH Applications

### 9.1 ConfigMap

```bash
kubectl create configmap hash-config \
  -n ai-platform \
  --from-literal=HASH_GRAPH_ALLOWED_URL_DOMAIN_PATTERN='(?:http://hash-frontend|http://localhost:3000)/@(?P<shortname>[\w-]+)/types/(?P<kind>(?:data-type)|(?:property-type)|(?:entity-type))/[\w\-_%]+/'
```

### 9.2 Deploy hash-graph

```bash
kubectl apply -f k8s/hash-graph/deployment.yaml
kubectl rollout status deployment/hash-graph -n ai-platform
```

### 9.3 Run Database Migration

```bash
kubectl exec -n ai-platform deployment/hash-api -- \
  node -e "require('./dist/seed-data/seed.js')" 2>/dev/null || \
kubectl exec -n ai-platform deployment/hash-graph -- \
  /usr/local/bin/hash-graph migrate \
  --user postgres --password postgres
```

### 9.4 Deploy hash-api

```bash
kubectl apply -f k8s/hash-api/deployment.yaml
kubectl rollout status deployment/hash-api -n ai-platform
```

### 9.5 Run System Graph Initialization

```bash
kubectl exec -n ai-platform deployment/hash-api -- \
  node -e "
const { ensureSystemGraphIsInitialized } = require('./dist/graph/ensure-system-graph-is-initialized');
ensureSystemGraphIsInitialized().then(() => { console.log('Done'); process.exit(0); }).catch(e => { console.error(e); process.exit(1); });
"
```

### 9.6 Deploy hash-frontend

```bash
kubectl apply -f k8s/hash-frontend/deployment.yaml
kubectl rollout status deployment/hash-frontend -n ai-platform
```

---

## Step 10 — ตรวจสอบ External IPs

```bash
kubectl get svc -n ai-platform | grep LoadBalancer
```

ควรเห็น IPs สำหรับ:
- `hash-frontend` — เปิดใน browser
- `hash-kratos-public` — Kratos auth endpoint
- `hash-api` — GraphQL API

อัปเดต Windows hosts file (`C:\Windows\System32\drivers\etc\hosts`):

```
<FRONTEND_IP>    hash-frontend
<API_IP>         hash-api
<KRATOS_IP>      hash-kratos-public
```

<!-- 📸 รูปแนะนำ: screenshot ผลลัพธ์ `kubectl get pods -n ai-platform` แสดงทุก pod STATUS=Running -->

---

## Step 11 — Sign Up ผู้ใช้แรก

1. เปิด browser ไปที่ `http://hash-frontend/signup`

<!-- 📸 รูปแนะนำ: screenshot หน้า signup ของ HASH (http://hash-frontend/signup) -->

2. กรอก email และ password แล้วกด Sign Up

<!-- 📸 รูปแนะนำ: screenshot หน้า "VERIFY YOUR EMAIL ADDRESS" หลังกด Sign Up สำเร็จ -->

3. ดึง verification code จาก Kratos admin:

```bash
kubectl exec -n ai-platform deployment/hash-kratos -- \
  wget -qO- "http://localhost:4434/admin/courier/messages" 2>/dev/null | \
  python3 -m json.tool | grep -A3 "body"
```

4. นำ code ไปกรอกในหน้า verify แล้วกด Submit

<!-- 📸 รูปแนะนำ: screenshot หน้า "Thanks for confirming your account" พร้อม Step One: Email address verified ติ๊กถูก -->

5. กรอก Display Name และ Username แล้วกด Continue

<!-- 📸 รูปแนะนำ: screenshot HASH dashboard หลัง login สำเร็จ แสดง Home, Entities, Types ในเมนูซ้าย -->

---

## Step 12 — สร้าง Entity Types (Ontology)

ไปที่ `http://hash-frontend/types` → **Create type +** → Entity Type

<!-- 📸 รูปแนะนำ: screenshot หน้า Types แสดง "0 in your webs" ก่อนเริ่มสร้าง -->

### 12.1 Category

- **Singular name:** `Category`
- **Pluralized name:** `Categories`
- **Description:** `A hierarchical grouping for organizing products into logical sections`
- **Properties:** Name (Text), Description (Text)
- **Links:** Has Parent → Category

<!-- 📸 รูปแนะนำ: screenshot หน้า editor ของ Category entity type แสดง Properties และ Links ครบ ก่อนกด Create -->

### 12.2 Supplier

- **Singular name:** `Supplier`
- **Pluralized name:** `Suppliers`
- **Description:** `A company or individual that provides products or goods to be sold in inventory`
- **Properties:** Name (Text), Description (Text), Email (Email)

### 12.3 Product

- **Singular name:** `Product`
- **Pluralized name:** `Products`
- **Description:** `A physical or digital item held in inventory that can be bought or sold, identified by a unique SKU`
- **Properties:** Name (Text), Description (Text), Brand (Text), SKU (Text), Price (Number), Quantity (Number)
- **Links:** Belongs To → Category, Supplied By → Supplier

<!-- 📸 รูปแนะนำ: screenshot หน้า editor ของ Product entity type แสดง Properties ครบ 6 ตัว + Links 2 ตัว (Belongs To → Category, Supplied By → Supplier) -->

<!-- 📸 รูปแนะนำ: screenshot หน้า Types list แสดง "3 in your webs" (Category, Supplier, Product) -->

---

## Step 13 — Ingest Data

ไปที่ `http://hash-frontend/entities` → **Create new entity +** → เลือก type

### Categories (สร้างก่อน)

| Name | Description |
|------|-------------|
| Electronics | Electronic devices and accessories |
| Clothing | Apparel and fashion items |
| Food & Beverage | Food products and drinks |

### Suppliers

| Name | Description | Email |
|------|-------------|-------|
| TechCorp Thailand | Electronics importer and distributor | contact@techcorp.th |
| FashionHub Co. | Clothing and apparel wholesale supplier | info@fashionhub.co.th |

### Products

| Name | Brand | SKU | Price | Qty | Category | Supplier |
|------|-------|-----|-------|-----|----------|---------|
| iPhone 15 | Apple | ELEC-PHONE-001 | 32900 | 50 | Electronics | TechCorp Thailand |
| Samsung Galaxy S24 | Samsung | ELEC-PHONE-002 | 28900 | 30 | Electronics | TechCorp Thailand |
| Sony WH-1000XM5 | Sony | ELEC-HEAD-001 | 12900 | 25 | Electronics | TechCorp Thailand |
| Levi's 501 Jeans | Levi's | CLTH-JEANS-001 | 2490 | 100 | Clothing | FashionHub Co. |
| Uniqlo Heattech Shirt | Uniqlo | CLTH-SHIRT-001 | 690 | 200 | Clothing | FashionHub Co. |

<!-- 📸 รูปแนะนำ: screenshot หน้า entity detail ของ iPhone 15 แสดง Properties ครบ (brand, price, sku, quantity) + Outgoing Links: Belongs To → Electronics, Supplied By → TechCorp Thailand -->

<!-- 📸 รูปแนะนำ: screenshot หน้า Entities list แสดง entities ทั้งหมด (Categories + Suppliers + Products) ในตาราง -->

---

## Step 14 — Deploy RAG Bridge

### 14.1 Build และ Push image

```bash
cd ~/lodash-work/hash-knowledge-graph/rag-bridge

docker build -t asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-rag-bridge:latest .
docker push asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-rag-bridge:latest
```

### 14.2 Deploy

```bash
kubectl apply -f k8s/rag-bridge/deployment.yaml
kubectl rollout status deployment/hash-rag-bridge -n ai-platform
```

### 14.3 ทดสอบ RAG Query

```bash
RAG_IP=$(kubectl get svc hash-rag-bridge -n ai-platform \
  -o jsonpath='{.status.loadBalancer.ingress[0].ip}')

# ทดสอบ health
curl http://$RAG_IP:8000/health

# ทดสอบ query
curl -s http://$RAG_IP:8000/query \
  -H "Content-Type: application/json" \
  -d '{"question": "สินค้า Electronics ราคาต่ำกว่า 15000 บาทมีอะไรบ้าง?"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['answer'])"
```

<!-- 📸 รูปแนะนำ: screenshot terminal แสดงผลลัพธ์ RAG query ที่ Claude ตอบถูกต้อง เช่น "Sony WH-1000XM5 ราคา 12,900 บาท" -->

---

## Step 15 — Monitoring

```bash
# Port-forward Grafana
kubectl port-forward svc/prometheus-grafana -n monitoring 3000:80 --address 0.0.0.0

# ดู password
kubectl get secret prometheus-grafana -n monitoring \
  -o jsonpath='{.data.admin-password}' | base64 -d
```

เปิด `http://localhost:3000` → Dashboards → **Kubernetes / Compute Resources / Namespace (Pods)** → namespace: `ai-platform`

<!-- 📸 รูปแนะนำ: screenshot Grafana dashboard "Kubernetes / Compute Resources / Namespace (Pods)" แสดง CPU/Memory usage ของ namespace ai-platform พร้อม pod list -->

---

## Step 16 — Smoke Test

```bash
echo "=== Smoke Test ===" && \
echo -n "hash-graph: " && kubectl exec -n ai-platform deployment/hash-api -- curl -s http://hash-graph:4000/health && echo && \
echo -n "hash-api:   " && kubectl exec -n ai-platform deployment/hash-api -- curl -s -o /dev/null -w "%{http_code}" -X POST http://localhost:5001/graphql -H "Content-Type: application/json" -d '{"query":"{__typename}"}' && echo && \
echo -n "rag-bridge: " && curl -s http://$RAG_IP:8000/health && echo && \
echo -n "kratos:     " && kubectl exec -n ai-platform deployment/hash-api -- curl -s http://hash-kratos-public:4433/health/ready && echo && \
echo -n "redis:      " && kubectl exec -n ai-platform hash-redis-master-0 -- redis-cli ping
```

Output ที่ถูกต้อง:
```
hash-graph: Healthy
hash-api:   200
rag-bridge: {"status":"ok"}
kratos:     {"status":"ok"}
redis:      PONG
```

<!-- 📸 รูปแนะนำ: screenshot terminal แสดงผล Smoke Test ทุกบรรทัดผ่านครบ -->

---

## Scale Down (ประหยัด cost)

```powershell
gcloud container clusters resize sre-lab-cluster `
  --node-pool=default-pool --num-nodes=0 `
  --zone=asia-southeast1-c
```

---

## Docker Images

| Image | Registry |
|-------|----------|
| hash-graph | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-graph:latest |
| hash-api | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-api:latest |
| hash-frontend | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-frontend:latest |
| hash-rag-bridge | asia-southeast1-docker.pkg.dev/sre-lab-493007/cadence/hash-rag-bridge:latest |

---

## RAG Query Examples

```bash
# สินค้าราคาถูก
curl -s http://$RAG_IP:8000/query -H "Content-Type: application/json" \
  -d '{"question": "สินค้าราคาต่ำกว่า 1000 บาทมีอะไรบ้าง?"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['answer'])"

# stock น้อยที่สุด
curl -s http://$RAG_IP:8000/query -H "Content-Type: application/json" \
  -d '{"question": "สินค้าไหนมี stock เหลือน้อยที่สุด?"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['answer'])"

# ติดต่อ supplier
curl -s http://$RAG_IP:8000/query -H "Content-Type: application/json" \
  -d '{"question": "ถ้าจะสั่ง iPhone 15 เพิ่ม ต้องติดต่อใคร?"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['answer'])"
```
