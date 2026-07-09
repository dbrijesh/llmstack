# SPEC: Self-Hosted Open-Source LLM Platform — Complete Stack

## Instruction to Claude Code

You are building a production-grade, fully self-hosted open-source LLM serving platform called **`llm-stack`**. Everything must be driven by a **single declarative config file** (`stack.yaml`) and deployable via scripts on bare-metal Linux, Docker Compose, and cloud GPU providers (Azure, AWS, RunPod, Vast.ai). Do not hardcode any model names, ports, GPU counts, or credentials — everything flows from `stack.yaml` + `.env`.

Work in phases (defined at the bottom). After each phase, run validation and show me the results before moving to the next phase.

---

## 1. Architecture Overview

Four layers, all containerized:

```
┌──────────────────────────────────────────────────────────┐
│  LAYER 4: ADMIN & USER UI                                │
│  Open WebUI (chat + admin, RBAC, model access control)   │
├──────────────────────────────────────────────────────────┤
│  LAYER 3: OBSERVABILITY                                  │
│  Grafana + Prometheus + exporters + LiteLLM usage DB     │
├──────────────────────────────────────────────────────────┤
│  LAYER 2: API GATEWAY                                    │
│  Nginx (TLS/edge) → LiteLLM Proxy (routing, keys,        │
│  budgets, rate limits, usage logging to Postgres)        │
├──────────────────────────────────────────────────────────┤
│  LAYER 1: INFERENCE                                      │
│  vLLM (primary, one container per model) +               │
│  Ollama (optional, for GGUF/lightweight models)          │
└──────────────────────────────────────────────────────────┘
```

All traffic: `Client → Nginx (443) → LiteLLM (4000) → vLLM/Ollama backends`. Open WebUI talks to LiteLLM (not directly to vLLM) so all usage is captured centrally.

---

## 2. Layer 1 — Inference (vLLM + optional Ollama)

### vLLM requirements
- One vLLM container per model entry in `stack.yaml`, each with OpenAI-compatible API (`/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`).
- Support per-model config: `tensor_parallel_size`, `pipeline_parallel_size`, `gpu_memory_utilization`, `max_model_len`, `dtype`, `quantization` (awq, gptq, fp8, bitsandbytes), `kv_cache_dtype`, `enable_prefix_caching`, `max_num_seqs`, `served_model_name`, `chat_template` override, `trust_remote_code`, tool-calling parser (`--enable-auto-tool-choice --tool-call-parser`), reasoning parser where applicable.
- GPU assignment per model via `CUDA_VISIBLE_DEVICES` derived from config (`gpus: [0,1]`).
- Expose vLLM Prometheus metrics (`/metrics`) for scraping.
- HuggingFace model cache on a shared host volume (`${MODELS_DIR}`) so models persist across container restarts; support `HF_TOKEN` for gated models (Gemma, etc).
- A model download pre-step (`scripts/models.sh pull <model-id>`) using `huggingface-cli` with resume support, so container start doesn't block on downloads.

### Model catalog (ship these as ready-made presets in `configs/models/`)
Provide tested preset YAML fragments (with sensible TP/quantization/max_len defaults and VRAM estimates in comments) for:

| Family | Example presets |
|---|---|
| Gemma | gemma-3-4b-it, gemma-3-27b-it |
| DeepSeek | DeepSeek-R1-Distill-Qwen-14B/32B, DeepSeek-V3 (multi-node note) |
| GLM | GLM-4-9B, GLM-4.5-Air |
| Qwen | Qwen3-14B, Qwen3-32B, Qwen3-Coder |
| Kimi | Kimi-K2 (note: massive — document multi-GPU/multi-node reqs; offer K2 via quantized/hosted-alternative note) |
| MiniMax | MiniMax-M1/M2 (document VRAM reqs) |
| Llama | Llama-3.3-70B-Instruct (AWQ preset for 2×A100) |
| Embeddings | BAAI/bge-m3 or similar (for Open WebUI RAG) |

For very large MoE models (Kimi K2, DeepSeek-V3, MiniMax), don't pretend they fit on one GPU — include a `SIZING.md` with honest VRAM math (weights + KV cache), quantization options, and a multi-node vLLM (ray) section marked "advanced".

### Ollama (optional, toggle in config)
- Single Ollama container for GGUF/lightweight models; registered in LiteLLM as additional backends.
- `scripts/models.sh pull-ollama <model>` wrapper.

---

## 3. Layer 2 — API Gateway (Nginx + LiteLLM)

### LiteLLM Proxy
- LiteLLM proxy container with Postgres backend (for keys, teams, budgets, spend logs) and Redis (for rate limiting/caching).
- Auto-generate `litellm-config.yaml` from `stack.yaml` (a Python/Jinja2 render script): every enabled model becomes a `model_list` entry pointing at its vLLM/Ollama backend.
- Features to configure:
  - Master key + virtual API keys, teams, per-key and per-team budgets and TPM/RPM limits
  - Load balancing/fallbacks between model replicas
  - Request/response logging, spend tracking per key/team/model
  - Prometheus metrics endpoint enabled (`/metrics`)
  - Optional response caching (Redis)
  - Model aliasing (e.g. `default-chat` → whichever model is designated default in `stack.yaml`)
- LiteLLM Admin UI enabled.

### Nginx
- Edge reverse proxy: TLS termination (self-signed by default; Let's Encrypt/certbot optional via config flag; support BYO certs), routes:
  - `/v1/*` → LiteLLM
  - `/grafana/` → Grafana
  - `/webui/` (or root `/`) → Open WebUI
  - `/litellm-admin/` → LiteLLM UI
- Security: rate limiting at edge, request size limits, security headers, basic-auth option for Grafana if not using Grafana auth, IP allowlist option in config.
- Streaming-safe config (`proxy_buffering off` for SSE, correct timeouts for long generations).

---

## 4. Layer 3 — Observability (Comprehensive)

### Components
- **Prometheus** — scrape configs auto-generated for: every vLLM instance, LiteLLM, node_exporter, dcgm-exporter (NVIDIA GPU metrics), cAdvisor (container metrics), nginx exporter, postgres exporter, Ollama (if enabled).
- **Grafana** — fully provisioned as code (datasources + dashboards in `observability/grafana/provisioning/`), no manual clicking. Admin password from `.env`.
- **Alertmanager** — optional toggle; alert rules included (GPU temp/VRAM saturation, vLLM queue depth, error rate, disk, OOM, service down). Route to webhook/Slack/email placeholders.
- **Loki + Promtail** (optional toggle) — centralized container logs, queryable in Grafana.

### Dashboards (provisioned JSON — build these, don't just link to them)
1. **LLM Usage Dashboard** — requests/min by model, tokens in/out by model/key/team, spend by team, latency P50/P95/P99, TTFT, streaming vs non-streaming, error rates, top consumers. Sources: LiteLLM Prometheus metrics + Postgres spend tables (add Postgres as a Grafana datasource for spend/usage SQL panels).
2. **vLLM Inference Dashboard** — running/waiting requests, KV cache utilization, prefix cache hit rate, generation throughput (tokens/s), time-to-first-token, time-per-output-token, preemptions, per-model panels via variable.
3. **GPU / System Dashboard** — per-GPU utilization, VRAM used/total, temperature, power draw, SM clocks (DCGM); CPU, RAM, disk I/O, network (node_exporter).
4. **Container / Stack Health Dashboard** — per-container CPU/mem, restarts, service up/down matrix, nginx req rate & 4xx/5xx.

---

## 5. Layer 4 — Open WebUI (Admin + User Portal)

- Open WebUI container connected to **LiteLLM** as its OpenAI-compatible backend (base URL + a dedicated virtual key).
- Configure via env in compose: auth enabled, signup disabled by default (admin creates users), RBAC (admin/user), model visibility controls, default model from `stack.yaml`.
- Persistent volume for its SQLite/Postgres data (make Postgres-backed optional toggle, reusing the stack Postgres).
- Enable RAG/document upload with the embeddings model served by vLLM (wire `RAG_EMBEDDING_ENGINE=openai` pointing at LiteLLM).
- Document the admin workflows in `docs/ADMIN.md`: creating users, restricting models per user/group, setting system prompts, viewing chat logs.

---

## 6. Configuration Model — Single Source of Truth

### `stack.yaml` (the ONE file users edit)
Design a clean schema, roughly:

```yaml
stack:
  name: llm-stack
  domain: llm.internal.example.com   # or IP
  tls: { mode: self-signed }          # self-signed | letsencrypt | byo | off

hardware:
  gpus: auto        # or explicit count; validated at deploy time

models:
  - id: qwen3-32b
    preset: qwen/qwen3-32b            # pulls from configs/models/ presets
    enabled: true
    gpus: [0, 1]
    overrides: { max_model_len: 32768, gpu_memory_utilization: 0.92 }
  - id: gemma-27b
    preset: google/gemma-3-27b-it
    enabled: false

gateway:
  litellm: { budgets_enabled: true, cache: true, default_model: qwen3-32b }
  rate_limits: { default_rpm: 60, default_tpm: 200000 }

observability:
  grafana: true
  alertmanager: false
  loki: false

ui:
  open_webui: { enabled: true, signup: false }

ollama:
  enabled: false
  models: [phi4, llama3.2:3b]

deployment:
  target: docker-compose   # docker-compose | azure | aws | runpod | vastai
```

### `.env` (secrets only, gitignored; ship `.env.example`)
`HF_TOKEN`, `LITELLM_MASTER_KEY`, `POSTGRES_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`, `WEBUI_SECRET_KEY`, cloud credentials.

### Config renderer
`scripts/render.py` (Python + Jinja2 + pydantic validation): reads `stack.yaml`, validates it (fail fast with clear errors: GPU over-allocation, VRAM estimate exceeding hardware, port clashes), and generates:
- `generated/docker-compose.yaml`
- `generated/litellm-config.yaml`
- `generated/prometheus.yml`
- `generated/nginx.conf`
- Grafana provisioning files

Never edit generated files by hand — regenerate.

---

## 7. Deployment — Scripts for Every Target

### Common CLI: `./llmstack` (bash entrypoint)
```
./llmstack validate        # schema + hardware validation
./llmstack render          # generate all configs
./llmstack up | down | restart [service]
./llmstack status          # health matrix of all services
./llmstack logs [service]
./llmstack models pull|list|rm <id>
./llmstack keys create --team <t> --budget <usd>   # wraps LiteLLM API
./llmstack test            # smoke test: curl chat completion through the full path
./llmstack backup | restore   # postgres + grafana + webui volumes
```

### Docker Compose (baseline)
- Compose file with profiles (`inference`, `gateway`, `observability`, `ui`) so layers can run independently.
- NVIDIA Container Toolkit prereq check in `scripts/preflight.sh` (driver version, nvidia-smi, docker, compose plugin, disk space, ports free) — install missing pieces on Ubuntu 22.04/24.04 with user confirmation.
- Healthchecks + `depends_on: condition: service_healthy` ordering; restart policies.

### Cloud provisioning (`deploy/<provider>/`)
Each provider gets: provision script, teardown script, and a README with cost notes.
- **Azure** (`deploy/azure/`): Bicep or az CLI script — resource group, NC-series/ND-series GPU VM (SKU from config), NSG (only 443/22), managed disk for models, cloud-init that installs Docker + NVIDIA toolkit, clones repo, runs `./llmstack up`. Optional: Azure DNS record.
- **AWS** (`deploy/aws/`): Terraform or CLI script — g5/g6/p4 instance from config, security group, EBS volume for models, user-data bootstrap, Elastic IP.
- **RunPod** (`deploy/runpod/`): script using RunPod API (`runpodctl`/REST) to launch a GPU pod from a Docker image or a start script; document network volume for model cache; expose ports via RunPod proxy.
- **Vast.ai** (`deploy/vastai/`): script using `vastai` CLI — search offers by GPU type/price from config, create instance with onstart script, port mappings.
- **Bare metal / on-prem**: `deploy/onprem/install.sh` = preflight + up.

Keep provisioning scripts thin: their only job is "get me a GPU box with Docker + NVIDIA runtime, then run the same compose stack". One stack, many launchpads.

---

## 8. Repository Structure

```
llm-stack/
├── llmstack                    # CLI entrypoint (bash)
├── stack.yaml                  # user-edited config
├── .env.example
├── scripts/
│   ├── render.py               # config → generated artifacts
│   ├── preflight.sh
│   ├── models.sh
│   ├── smoke-test.sh
│   └── backup.sh
├── configs/
│   └── models/                 # model presets (*.yaml with VRAM notes)
├── generated/                  # gitignored, output of render
├── gateway/                    # nginx templates, litellm template
├── observability/
│   ├── prometheus/             # scrape + alert rule templates
│   └── grafana/provisioning/   # datasources + 4 dashboard JSONs
├── deploy/
│   ├── azure/  aws/  runpod/  vastai/  onprem/
├── docs/
│   ├── QUICKSTART.md  SIZING.md  ADMIN.md  SECURITY.md  TROUBLESHOOTING.md
└── tests/                      # smoke tests, config validation tests
```

---

## 9. Security & Ops Requirements

- No service other than nginx exposed on the host by default; internal Docker network for everything else.
- All secrets via `.env`/env vars; never in `stack.yaml` or generated files committed to git.
- LiteLLM virtual keys for all consumers (Open WebUI gets its own key); master key never handed out.
- `docs/SECURITY.md`: TLS options, IP allowlisting, key rotation, updating images, CVE hygiene.
- Backup/restore covers Postgres (LiteLLM spend/keys), Grafana, Open WebUI data.
- Pin image versions in a single `versions.env`; document upgrade procedure.

---

## 10. Acceptance Criteria (test these)

1. Fresh Ubuntu 22.04 GPU box: `./scripts/preflight.sh && ./llmstack render && ./llmstack up` brings the full stack healthy in one pass.
2. `curl https://<host>/v1/chat/completions` with a virtual key streams a response from the default model through Nginx → LiteLLM → vLLM.
3. Open WebUI login works; user sees only allowed models; a chat round-trip succeeds; document upload + RAG query works via the embeddings model.
4. Grafana shows live data on all four dashboards within 2 minutes of first request (tokens, GPU VRAM, KV cache, container health).
5. Disabling a model in `stack.yaml` + `render` + `up` removes it cleanly; enabling a second model on separate GPUs works concurrently.
6. Budget enforcement: a key with a $0.01 budget gets rejected after exceeding it; spend appears in Grafana.
7. `./llmstack backup` then destroy volumes then `restore` recovers keys, dashboards, and WebUI users.
8. RunPod and Vast.ai scripts produce a working stack reachable over their proxy/port mappings.

---

## 11. Implementation Phases (work in this order, validate each)

- **Phase 1 — Skeleton & config engine**: repo structure, `stack.yaml` schema + pydantic validation, `render.py`, CLI entrypoint, preflight script. Validate: render produces correct compose for a 2-model sample config.
- **Phase 2 — Inference layer**: vLLM services from config, model presets catalog, model download tooling, Ollama toggle. Validate: one small model (e.g. Qwen3-4B or gemma-3-4b) serving locally.
- **Phase 3 — Gateway**: LiteLLM + Postgres + Redis, generated litellm-config, Nginx with TLS + streaming, key management commands. Validate: end-to-end curl through nginx with a virtual key.
- **Phase 4 — Observability**: Prometheus + all exporters, the 4 provisioned Grafana dashboards, optional Alertmanager/Loki. Validate: dashboards populate under load (include a small load-gen script).
- **Phase 5 — Open WebUI**: wired to LiteLLM, RBAC, RAG via vLLM embeddings. Validate: acceptance criterion 3.
- **Phase 6 — Cloud deploys**: azure/aws/runpod/vastai/onprem scripts + docs. Validate: dry-run/plan output for each; live test where possible.
- **Phase 7 — Hardening & docs**: security pass, backup/restore, SIZING.md with VRAM math per preset, TROUBLESHOOTING.md, smoke-test suite.

Throughout: prefer boring, well-documented defaults; add comments explaining every non-obvious flag (especially vLLM flags); fail loudly with actionable error messages.
