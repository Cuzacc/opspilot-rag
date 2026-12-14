<div align="center">

# OpsPilot-RAG

**An AI SRE incident and runbook assistant, delivered GitOps-style to GKE Autopilot.**

Ask *"Pod stuck in CrashLoopBackOff after a deploy, what now?"* in English or Vietnamese, follow up in the same conversation, and get a step-by-step answer that cites the runbook it came from.
Retrieval runs on CPU in well under a millisecond. Gemini is optional: without a key, a deterministic fallback keeps answering.

[![CI/CD](https://github.com/Cuzacc/opspilot-rag/actions/workflows/ci-cd.yml/badge.svg?branch=main)](https://github.com/Cuzacc/opspilot-rag/actions/workflows/ci-cd.yml)
![GitHub Actions](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)
![Argo CD](https://img.shields.io/badge/GitOps-Argo%20CD-EF7B4D?logo=argo&logoColor=white)
![GKE Autopilot](https://img.shields.io/badge/GKE-Autopilot-4285F4?logo=googlecloud&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-Helm-326CE5?logo=kubernetes&logoColor=white)
![Terraform](https://img.shields.io/badge/IaC-Terraform-844FBA?logo=terraform&logoColor=white)
![Trivy](https://img.shields.io/badge/DevSecOps-Trivy%20gate-1904DA)
![Prometheus](https://img.shields.io/badge/Metrics-Prometheus-E6522C?logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Dashboards-Grafana-F46800?logo=grafana&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12%20%C2%B7%20FastAPI-3776AB?logo=python&logoColor=white)

[Architecture](#architecture) · [Evidence](#screenshots--verification-evidence) · [Trade-offs](#engineering-trade-offs) · [Quick start](#quick-start) · [Roadmap](#roadmap)

</div>

---

## Why this project

During an incident, on-call engineers lose minutes searching a wiki for the right runbook. OpsPilot-RAG turns a team's runbooks into a chat assistant.

The repository around it is built the way a fintech platform team would run a production service:

- everything is defined as code;
- every deploy goes through Git and is auditable;
- images are scanned before they ship;
- the service keeps answering when its dependencies fail.

## Highlights

- **End-to-end GitOps.** GitHub Actions lints, tests, builds and smoke-tests the image, scans it with Trivy, and pushes it to GHCR. A bot commit then bumps the Helm image tag, and Argo CD syncs it with automated *prune* and *selfHeal*.
- **Infrastructure as code on GCP.** Terraform provisions:
  - a custom VPC with secondary IP ranges for pods and services;
  - Cloud NAT;
  - Artifact Registry;
  - a regional **GKE Autopilot** cluster in `asia-southeast1` (Singapore) with Workload Identity, so no service-account keys are used;
  - a dedicated least-privilege service account for the nodes, instead of the Compute Engine default one.
- **Hardened workload.** Pods meet the Kubernetes *restricted* Pod Security Standard:
  - non-root UID 10001;
  - read-only root filesystem;
  - all Linux capabilities dropped;
  - seccomp `RuntimeDefault`;
  - no service-account token mounted.
- **Zero-downtime operations.**
  - Rolling updates with `maxUnavailable: 0`.
  - An HPA scales from 2 to 6 replicas at 65% CPU.
  - A PDB keeps at least one pod available.
  - Pods spread across zones.
- **Degrades instead of failing.**
  - The Redis cache fails open behind a circuit breaker.
  - LLM errors fall back to a deterministic answer.
  - Readiness never depends on optional dependencies.
- **Hybrid RAG with Gemini.** With `GEMINI_API_KEY` set, Gemini answers using the retrieved runbook sections as grounding and cites their file names. It also reasons about DevOps questions no runbook covers, keeps the conversation context, and replies in the user's language (English or Vietnamese). Without a key, or when the call fails, a deterministic extractive answer keeps CI, k6 and offline demos working.
- **Developer-console UI.** One self-contained page with no build step:
  - live status pills fed by `/api/v1/info`;
  - a runbook sidebar with a preview drawer;
  - Markdown answers with highlighted code and one-click copy;
  - telemetry badges under every answer: latency, cache HIT/MISS, model, sources.
- **Observable.** Custom Prometheus metrics for rate, errors and duration (RED), three alert rules, an auto-provisioned Grafana dashboard, and a k6 load test that enforces p95 < 200 ms with < 1% errors.
- **Supply-chain aware.** The Trivy action is pinned to a commit SHA after the March 2026 tag hijack. Dependabot keeps Actions, pip, Docker and Terraform up to date.
- **Tested.** 100 pytest tests at 96% coverage, plus ruff, Helm lint, promtool and `terraform validate`. They cover multi-turn conversations, the Gemini request and its fallback, and a retrieval golden set built from every question the UI, k6 test and README show.

## Architecture

```mermaid
flowchart TB
    dev(["Developer"]) -->|git push| repo["GitHub repository<br/>main branch"]

    subgraph ci["GitHub Actions CI/CD"]
        direction LR
        lint["Lint + tests<br/>ruff · pytest · helm lint"] --> build["Build image<br/>multi-stage · non-root"]
        build --> smoke["Smoke test<br/>container"]
        smoke --> trivy{"Trivy gate<br/>fixable CRITICAL?"}
        trivy -->|found| blocked["Fail<br/>nothing pushed"]
        trivy -->|clean| push["Push image<br/>tag sha-xxxxxxx"]
        push --> bump["Bump image.tag<br/>in values.yaml"]
    end

    repo --> ci
    ci -->|scanned image| ghcr[("GHCR")]
    ci -->|bot commit| repo

    subgraph gcp["Google Cloud · asia-southeast1 · provisioned by Terraform"]
        subgraph gke["GKE Autopilot · Workload Identity"]
            argo["Argo CD<br/>auto-sync · prune · selfHeal"]
            api["rag-api pods<br/>HPA 2-6 · PDB · read-only FS"]
            redis[("Redis<br/>LRU response cache")]
            prom["Prometheus<br/>scrape + alert rules"]
            graf["Grafana<br/>RED · cache · RAG latency"]
        end
        ar[("Artifact Registry")]
    end

    repo -->|watches Helm chart| argo
    argo -->|sync| api
    ghcr -->|image pull| api
    ar -.->|alternative registry| api
    api -->|cache get / set| redis
    api -.->|optional| gemini["Gemini API"]
    prom -->|scrape /metrics| api
    graf --> prom
    sre(["On-call SRE"]) -->|POST /api/v1/chat| api
```

**Request path.** Each chat request goes through these steps:

1. Redis lookup, keyed on the question, `top_k` and the conversation history. A hit returns immediately.
2. Hybrid BM25 + TF-IDF retrieval over 48 runbook sections. A vague follow-up such as *"what should I check first?"* borrows terms from the last two questions.
3. The answer:
   - **Gemini:** the retrieved sections go into the prompt as grounding, together with the conversation so far. Gemini cites a runbook when it is relevant and answers from general DevOps knowledge when none is.
   - **Fallback:** a deterministic extractive answer, used when no key is set or the call fails.
4. Cache write. Failed Gemini calls are never cached.
5. Metrics recorded.

**Where Prometheus and Grafana come from.**
- **Locally:** Docker Compose runs them next to the app, with a provisioned datasource and dashboard.
- **In a cluster:** the chart ships an optional `ServiceMonitor` for the Prometheus Operator (kube-prometheus-stack).

| Layer | Technology |
|---|---|
| Application | Python 3.12, FastAPI, httpx, redis-py, prometheus-client |
| Retrieval / LLM | Pure-Python BM25 + TF-IDF hybrid ranker, Gemini `generateContent` REST API (optional) |
| UI | One HTML page in vanilla JS; marked, DOMPurify and highlight.js from jsDelivr, pinned with SRI hashes |
| Container | Multi-stage Docker on `python:3.12-slim`, non-root, `HEALTHCHECK` |
| Orchestration | Kubernetes, Helm 3, kind (local), GKE Autopilot (cloud) |
| Delivery | GitHub Actions, GitHub Container Registry, Argo CD |
| Security | Trivy, Dependabot, Workload Identity, Pod Security hardening |
| Infrastructure | Terraform (Google provider 6.x) |
| Observability | Prometheus, Grafana, k6 |

## Screenshots & Verification Evidence

### Verified locally

| Check | Reproduce with | Result |
|---|---|---|
| Lint and format | `make lint` | ruff: all checks passed |
| Unit and API tests | `make test` | 100 passed, 96% coverage |
| Retrieval quality | `cd app/rag-api && pytest -k retrieval` | 43 passed. The right runbook ranks first for every question the UI, k6 test and README show: 32 golden checks, plus the drawer's question for all 8 runbooks. 5 vague follow-ups stay on the previous topic |
| Retrieval latency | 4,000 queries over 48 chunks | sub-millisecond: p95 0.1–0.5 ms across runs on a laptop CPU |
| Config validation | `make validate` | All 12 YAML/JSON files parse; required settings present |
| Helm chart | `make helm-lint` | 0 failures. Renders Deployment, Service, HPA, PDB, ServiceMonitor and Redis |
| Prometheus | `make prom-check` | Config valid, 3 alert rules valid |
| Terraform | `make tf-fmt tf-validate` | Formatted; configuration valid |
| Container | `make docker-build` + smoke run | 279 MB. Runs as UID 10001 on a read-only filesystem; `HEALTHCHECK` healthy |

### Screenshots

#### 1. CI/CD pipeline
Lint → tests → build → smoke test → Trivy gate → push to GHCR → GitOps tag bump.

<!-- Save as docs/images/01-github-actions.png, then replace the placeholder line with:
![GitHub Actions pipeline](docs/images/01-github-actions.png) -->
> *Screenshot placeholder: a green `ci-cd` workflow run showing all three jobs.*

#### 2. Chat UI
A cited answer with its telemetry badges (latency, cache HIT/MISS, model, sources), next to the runbook sidebar and the live status pills.

<!-- Save as docs/images/02-chat-ui.png, then replace the placeholder line with:
![OpsPilot chat UI](docs/images/02-chat-ui.png) -->
> *Screenshot placeholder: the chat UI answering "Pod stuck in CrashLoopBackOff after deploy", scrolled so the telemetry badges show.*

#### 3. Grafana dashboard
RED metrics, cache hit ratio and RAG retrieval latency during a k6 run.

<!-- Save as docs/images/03-grafana.png, then replace the placeholder line with:
![Grafana dashboard](docs/images/03-grafana.png) -->
> *Screenshot placeholder: the "OpsPilot-RAG Overview" dashboard under load.*

#### 4. Argo CD
Application `opspilot` *Synced* and *Healthy* on GKE Autopilot.

<!-- Save as docs/images/04-argocd.png, then replace the placeholder line with:
![Argo CD application](docs/images/04-argocd.png) -->
> *Screenshot placeholder: the Argo CD resource tree for the `opspilot` application.*

#### 5. Optional extras

<!-- Save as docs/images/05-k6.png and docs/images/06-prometheus-alerts.png, then replace the placeholder line with:
![k6 summary](docs/images/05-k6.png)
![Prometheus alerts](docs/images/06-prometheus-alerts.png) -->
> *Screenshot placeholder: k6 summary with all thresholds passing, and the Prometheus Alerts page.*

## Engineering trade-offs

| Decision | Why I chose it | Trade-off I accepted (and what I'd do at scale) |
|---|---|---|
| **GKE Autopilot** instead of GKE Standard or Cloud Run | <ul><li>Google manages nodes: patching, upgrades, bin-packing.</li><li>Billing follows pod resource requests.</li><li>A security baseline is enforced (no privileged pods), and Workload Identity is on by default.</li><li>A regional control plane in Singapore sits close to Southeast Asian users.</li><li>Unlike Cloud Run, it still exposes the Kubernetes primitives this project exercises: HPA, PDB, Argo CD.</li></ul> | <ul><li>Less node-level control: no privileged DaemonSets, constrained CPU-to-memory ratios.</li><li>Per-pod pricing can cost more than well-packed Standard nodes for large, steady workloads.</li><li>Scale-out that needs new nodes can take a minute or two, so I keep `minReplicas: 2` and an aggressive scale-up policy.</li></ul> |
| **Redis response cache** in front of RAG | <ul><li>During an incident, many people ask the same question.</li><li>A cache hit skips retrieval and the LLM call, which costs seconds and per-token fees, and returns in about a millisecond.</li><li>The key combines the mode with `sha256(question + top_k + history)`, so a follow-up is cached per conversation. The TTL is 300 s.</li><li>The cache fails open: 250 ms timeout, no retries, then a 30 s circuit breaker that reports `outcome="bypass"`.</li></ul> | <ul><li>Exact-match only; a semantic cache would raise the hit ratio.</li><li>After a runbook edit, answers can be stale for up to one TTL. Bumping the `v2` key prefix invalidates the cache.</li><li>One more component to run; production would use Memorystore.</li><li>Degraded answers (Gemini failures) are never cached.</li></ul> |
| **Non-root + `readOnlyRootFilesystem`** | <ul><li>Shrinks the blast radius of a remote-code-execution bug: an attacker cannot drop binaries, modify the app, or persist anything.</li><li>It is the kind of baseline fintech platforms enforce through the *restricted* Pod Security Standard.</li></ul> | <ul><li>The app must never write to disk. That required `PYTHONDONTWRITEBYTECODE=1`, root-owned code, and a 32 Mi in-memory `emptyDir` at `/tmp`.</li><li>Live debugging is harder (no `apt install` inside a pod); use ephemeral debug containers instead.</li></ul> |
| **Trivy gate in CI** | <ul><li>Shift-left: an image with a fixable CRITICAL CVE never reaches the registry, so it can never be deployed.</li><li>`ignore-unfixed` keeps the gate actionable.</li><li>The action is pinned to a commit SHA because version tags are mutable.</li></ul> | <ul><li>A newly published CVE can break an unrelated build. Handle that with a reviewed `.trivyignore` that has an expiry date.</li><li>Scanning is not runtime protection. Next steps: SBOMs, cosign signatures, and Binary Authorization.</li></ul> |
| **Pull-based GitOps (Argo CD)** instead of `kubectl apply` from CI | <ul><li>CI holds no cluster credentials.</li><li>Git is the audit log: who changed what, and when.</li><li>Drift is reverted automatically (*selfHeal*).</li><li>Rollback is a `git revert`.</li></ul> | <ul><li>One more system to operate.</li><li>Bot commits add noise to the history.</li><li>HPA-owned `replicas` must be excluded with `ignoreDifferences`, or Argo CD and the HPA fight each other.</li></ul> |
| **Hybrid BM25 + TF-IDF** instead of embeddings | <ul><li>No GPU and no model download.</li><li>Deterministic, explainable scores.</li><li>Under 1 ms per query.</li><li>Section-level chunks give precise citations.</li></ul> | <ul><li>No semantic matching of paraphrases.</li><li>For a larger corpus I'd add embeddings (pgvector or Vertex AI Vector Search) and keep this scorer as a hybrid re-ranker.</li></ul> |
| **Gemini answers every question** (hybrid prompt), not only runbook matches | <ul><li>On-call questions often fall between runbooks. *"How do I design a safe canary rollout?"* deserves an answer, not "no match".</li><li>The prompt still grounds answers in the retrieved sections and asks for the file name as a citation, so runbook answers stay checkable.</li><li>The deterministic fallback keeps CI, k6 and offline demos independent of a third-party API.</li></ul> | <ul><li>Every uncached question costs an API call, and an open scope invites off-topic use. The prompt declines non-technical requests; at scale I'd add per-user rate limits and a token-budget alert.</li><li>Answers come back whole, not streamed. That keeps caching and metrics simple, and a "Thinking" indicator covers the wait. Next step: server-sent events.</li><li>General-knowledge answers are not backed by internal docs, so the UI labels them "General knowledge" instead of listing sources.</li></ul> |

## Quick start

| Tool | Needed for |
|---|---|
| Docker (with Compose v2) | Everything |
| kind, kubectl, Helm 3 | Local Kubernetes |
| gcloud CLI + `gke-gcloud-auth-plugin`, Terraform ≥ 1.6 | GCP |
| k6 (optional) | Load test (or run it through Docker) |

### A. Local stack with Docker Compose

```bash
git clone https://github.com/Cuzacc/opspilot-rag.git
cd opspilot-rag
cp .env.example .env            # optional: add GEMINI_API_KEY (.env is git-ignored)
docker compose up -d --build

curl -s http://localhost:8000/ready
curl -s http://localhost:8000/api/v1/info      # LLM mode, Redis status, runbooks
curl -s -X POST http://localhost:8000/api/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{"question": "Pod stuck in CrashLoopBackOff after deploy", "top_k": 3}'

# A follow-up: send the earlier turns, oldest first, in "history"
curl -s -X POST http://localhost:8000/api/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{"question": "What should I check first?", "top_k": 3,
       "history": [{"role": "user", "content": "Pod stuck in CrashLoopBackOff after deploy"},
                   {"role": "assistant", "content": "<the previous answer>"}]}'
```

Compose passes only the `GEMINI_*` variables from `.env` to rag-api. With the key left empty, the service runs in local-fallback mode.

| Service | URL |
|---|---|
| Chat UI | http://localhost:8000 |
| OpenAPI docs | http://localhost:8000/docs |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 (anonymous viewer, or `admin` / `admin`) |

To stop everything: `docker compose down -v`.

### B. Local Kubernetes with kind and Helm

```bash
kind create cluster --config deploy/kind/kind-config.yaml
docker build -t opspilot-rag:local app/rag-api
kind load docker-image opspilot-rag:local --name opspilot

helm upgrade --install opspilot deploy/helm/opspilot \
  --namespace opspilot --create-namespace \
  --set image.repository=opspilot-rag --set image.tag=local --set image.pullPolicy=Never
kubectl -n opspilot rollout status deploy/opspilot --timeout=180s
kubectl -n opspilot get pods,hpa,pdb
kubectl -n opspilot port-forward svc/opspilot 8000:80      # then open http://localhost:8000
```

Optional: install metrics-server so the HPA can read CPU metrics on kind.

```bash
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type=json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
```

To clean up: `kind delete cluster --name opspilot`.

### C. Google Cloud with Terraform and Argo CD

```bash
# 1. Authenticate
gcloud auth login
gcloud auth application-default login
gcloud config set project <YOUR_GCP_PROJECT_ID>
gcloud components install gke-gcloud-auth-plugin

# 2. Provision the VPC, Cloud NAT, Artifact Registry and the GKE Autopilot cluster
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # set project_id; add your IP to master_authorized_networks
terraform init
terraform plan -out=tfplan
terraform apply tfplan
$(terraform output -raw get_credentials_command)
cd ../..

# 3. Install Argo CD and register the application
kubectl create namespace argocd
kubectl apply -n argocd -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml
kubectl -n argocd rollout status deploy/argocd-server --timeout=300s
kubectl apply -f deploy/argocd/application.yaml
kubectl -n argocd get applications.argoproj.io opspilot
```

Before step 3, push to `main` once and let CI finish. That run:

1. publishes `ghcr.io/cuzacc/opspilot-rag:sha-<commit>`;
2. commits that tag to `values.yaml`.

Then make the GHCR package public, or add an `imagePullSecret`, so the cluster can pull the image.

Optional: Gemini answers on GKE. Create the Secret, then set `gemini.existingSecret: gemini` in `values.yaml` and push.

```bash
kubectl -n opspilot create secret generic gemini --from-literal=GEMINI_API_KEY=<your-key>
```

Teardown: set `deletion_protection = false` in `terraform.tfvars`, run `terraform apply`, then run `terraform destroy`.

### D. Load test with k6

```bash
# With k6 installed locally
k6 run -e BASE_URL=http://localhost:8000 tests/load/k6-chat-load.js

# Without installing k6: run it in Docker on the Compose network
docker run --rm -i --network opspilot_default -e BASE_URL=http://rag-api:8000 \
  grafana/k6 run - < tests/load/k6-chat-load.js
```

**Load profile:**
- Ramps to 10 VUs in 30 s.
- Ramps to 50 VUs over the next minute.
- Holds 50 VUs for 2 minutes, then ramps down.

**Thresholds:** `p(95) < 200 ms`, `http_req_failed < 1%`, `checks > 99%`. k6 exits non-zero if any threshold fails, so the test can gate a pipeline.

Run it with `GEMINI_API_KEY` empty. The thresholds measure this service, not a third-party LLM, and 50 VUs would burn through API quota.

Every step above also has a `make` target. Run `make help` to list them.

## Observability

| Metric | Type | Labels | Answers |
|---|---|---|---|
| `opspilot_http_requests_total` | counter | `method`, `endpoint`, `status` | Request rate and errors |
| `opspilot_http_request_duration_seconds` | histogram | `method`, `endpoint` | Latency (p50 / p95 / p99) |
| `opspilot_rag_retrieval_duration_seconds` | histogram | none | Retrieval latency |
| `opspilot_cache_requests_total` | counter | `outcome` = `hit` / `miss` / `bypass` | Cache hit ratio, Redis health |
| `opspilot_llm_requests_total` | counter | `mode` = `gemini` / `fallback`, `status` | LLM usage and failures |

The `endpoint` label holds the **route template**, and unknown paths become `unmatched`. A URL scanner therefore cannot blow up metric cardinality.

| Alert | Fires when | Severity |
|---|---|---|
| `HighErrorRate` | 5xx ratio > 5% for 5 min, with a minimum-traffic guard | critical |
| `HighRAGLatencyP95` | Retrieval p95 > 100 ms for 10 min | warning |
| `LowCacheHitRatio` | `hit / (hit + miss)` < 20% for 15 min, with a minimum-traffic guard | warning |

The auto-provisioned **OpsPilot-RAG Overview** dashboard has 11 panels in three rows:
- headline stats: RPS, error %, chat p95, cache hit ratio;
- RED time series;
- RAG retrieval latency, cache outcomes, and LLM mode/status.

## Security controls

| Control | Where |
|---|---|
| Non-root UID 10001, read-only root filesystem, all capabilities dropped, seccomp `RuntimeDefault` | `Dockerfile`, `values.yaml`, `docker-compose.yml` |
| No Kubernetes API token mounted in pods | `templates/deployment.yaml`, `templates/serviceaccount.yaml` |
| Least-privilege `GITHUB_TOKEN`, scoped per job | `.github/workflows/ci-cd.yml` |
| Trivy gate on fixable CRITICAL CVEs; action pinned by commit SHA | `.github/workflows/ci-cd.yml` |
| Automated dependency and action updates | `.github/dependabot.yml` |
| Workload Identity (no service-account keys) | `infra/terraform/main.tf` |
| Nodes run as a least-privilege service account (minimum GKE node role plus read access to one registry repository), not the Compute Engine default | `infra/terraform/main.tf` |
| Private nodes behind Cloud NAT; optional control-plane allow-list | `infra/terraform/main.tf` |
| No secrets in Git: `.env` and `*.tfvars` are ignored, the Gemini key comes from a Kubernetes Secret | `.gitignore`, `values.yaml` |
| Compose passes only the `GEMINI_*` variables to rag-api, not the whole `.env` | `docker-compose.yml` |
| UI scripts pinned by SRI hash. Model output is sanitized with DOMPurify, or HTML-escaped by the built-in renderer if the CDN is unreachable | `app/rag-api/app/static/index.html` |

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Chat UI |
| `GET` | `/health` | Liveness |
| `GET` | `/ready` | Readiness: returns 503 until the knowledge base is loaded |
| `GET` | `/metrics` | Prometheus metrics |
| `POST` | `/api/v1/chat` | Body `{"question": "...", "top_k": 3, "history": [...]}`. `top_k` is 1–8. `history` is optional: up to 20 earlier `{"role": "user" \| "assistant", "content": "..."}` messages, oldest first |
| `GET` | `/api/v1/info` | Live status for the UI: LLM mode and model, Redis (`up` / `down` / `disabled`), runbooks, suggestion chips |
| `GET` | `/api/v1/runbooks/{doc_id}` | One runbook's Markdown and sections, for the UI's preview drawer. Unknown ids return 404 |

**Chat response fields:**
- `answer`: Markdown.
- `mode`: `gemini` or `local-fallback`. `model` is the model version that answered, or `null`.
- `language`: `en` or `vi`, detected from the question.
- `cached` and `cache`: `hit`, `miss` or `bypass`.
- `sources`: the retrieved sections, with scores. `citations`: the runbook files the answer cites, in order of first mention.
- `retrieval_ms`, `latency_ms`.

<details>
<summary>Example response (real output, answer shortened)</summary>

```json
{
  "answer": "**Most relevant runbook:** Kubernetes Container OOMKilled (Out of Memory) [1]\n\n**Key findings:** ...\n\n**Recommended actions** ...\n1. Raise the memory limit (and request) in Helm values ...",
  "mode": "local-fallback",
  "model": null,
  "language": "en",
  "cached": false,
  "cache": "miss",
  "sources": [
    {"id": 1, "doc_id": "k8s-oomkilled", "file": "k8s-oomkilled.md", "title": "Kubernetes Container OOMKilled (Out of Memory)", "section": "Overview", "score": 0.8186},
    {"id": 2, "doc_id": "k8s-oomkilled", "file": "k8s-oomkilled.md", "title": "Kubernetes Container OOMKilled (Out of Memory)", "section": "Symptoms", "score": 0.6817},
    {"id": 3, "doc_id": "k8s-crashloopbackoff", "file": "k8s-crashloopbackoff.md", "title": "Kubernetes Pod CrashLoopBackOff", "section": "Diagnosis", "score": 0.5385}
  ],
  "citations": ["k8s-oomkilled.md", "k8s-crashloopbackoff.md"],
  "retrieval_ms": 0.488,
  "latency_ms": 1.431
}
```

</details>

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | empty | Empty means local-fallback mode |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model for `generateContent` (Helm: `config.geminiModel`) |
| `GEMINI_TIMEOUT_SECONDS` | `30` | Reasoning models think before they answer |
| `GEMINI_MAX_OUTPUT_TOKENS` | `8192` | Thinking tokens count against this limit, so a small value can leave the answer empty |
| `REDIS_URL` | empty | Empty disables the cache (`outcome="bypass"`) |
| `CACHE_TTL_SECONDS` | `300` | Response cache TTL |

Google lists `gemini-2.5-flash` as shut down on 1 December 2026, and routes its requests to a newer model. To pin a model, set `GEMINI_MODEL` to a current one from Google's model list. The `model` field in each response shows the version that actually answered.

## Repository layout

```text
.
├── .github/
│   ├── workflows/ci-cd.yml        # lint/test → build/scan/push → GitOps tag bump
│   └── dependabot.yml             # Actions, pip, Docker, Terraform updates
├── app/rag-api/
│   ├── app/                       # FastAPI service: retriever, cache, LLM client, metrics, UI
│   ├── knowledge_base/            # 8 SRE runbooks in Markdown (48 sections)
│   ├── tests/                     # 100 pytest tests
│   └── Dockerfile                 # multi-stage, non-root, HEALTHCHECK
├── deploy/
│   ├── argocd/application.yaml    # automated sync, prune, selfHeal
│   ├── helm/opspilot/             # Deployment, Service, HPA, PDB, ServiceMonitor, Redis
│   ├── kind/kind-config.yaml      # 1 control-plane node + 2 workers
│   └── observability/             # Prometheus config, alert rules, Grafana provisioning
├── infra/terraform/               # VPC, Cloud NAT, Artifact Registry, GKE Autopilot, Workload Identity
├── scripts/validate_configs.py    # YAML/JSON parsing plus semantic config checks
├── tests/load/k6-chat-load.js     # 50-VU load test with SLO thresholds
├── docs/images/                   # screenshots for this README
├── docker-compose.yml
└── Makefile
```

## Roadmap

- Sign images with cosign, attach an SBOM, and enforce signatures with Binary Authorization.
- Load the Gemini key from Secret Manager through External Secrets Operator.
- Enforce the *restricted* Pod Security Standard on the namespace, and add a NetworkPolicy so only rag-api can reach Redis.
- Alert on cache `bypass` and on lost scrape targets.
- Add an LLM latency histogram with SLO burn-rate alerts.
- Stream answers with server-sent events, and add per-user rate limits on the Gemini path.
- Canary releases with Argo Rollouts, gated on Prometheus metrics.
- Embeddings (pgvector or Vertex AI Vector Search) as a second retriever, plus a semantic cache.
- Move Redis to Memorystore for high availability.

---

Built by [@Cuzacc](https://github.com/Cuzacc) as a DevOps / SRE portfolio project.
