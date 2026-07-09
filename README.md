# llm-stack

A production-grade, fully self-hosted, open-source LLM serving platform.
One declarative config file (`stack.yaml`) drives everything — nothing is
hardcoded. Deploy the same stack to bare-metal Linux, Docker Compose on any
box, or a freshly-provisioned GPU instance on Azure, AWS, RunPod, or
Vast.ai.

```
Inference (vLLM / Ollama)
   -> API Gateway (Nginx + LiteLLM)
   -> Observability (Prometheus / Grafana / Alertmanager / Loki)
   -> Admin & User UI (Open WebUI)
```

See `llm-stack-spec.md` for the full design spec this repo implements.

## Get started

```bash
git clone <this-repo> llm-stack && cd llm-stack
./llmstack preflight              # checks/installs Docker + NVIDIA runtime (Ubuntu 22.04/24.04)
cp .env.example .env              # fill in secrets
vim stack.yaml                    # pick models, ports, TLS mode, GPUs
./llmstack validate && ./llmstack render && ./llmstack up
./llmstack test                   # smoke test through nginx -> litellm -> vllm
```

Full walkthrough: [`docs/QUICKSTART.md`](docs/QUICKSTART.md)

## Docs

| Doc | Covers |
|---|---|
| [`docs/HOW_IT_WORKS.md`](docs/HOW_IT_WORKS.md) | The config pipeline and request path, in plain terms |
| [`docs/QUICKSTART.md`](docs/QUICKSTART.md) | First deploy, end to end |
| [`docs/SIZING.md`](docs/SIZING.md) | Which models fit your hardware, honest VRAM math, quantization tradeoffs, multi-node notes |
| [`docs/ADMIN.md`](docs/ADMIN.md) | Day-2 ops: models, keys/budgets, users, backup/restore |
| [`docs/SECURITY.md`](docs/SECURITY.md) | Network exposure model, secrets, TLS, key hygiene |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | Common failure modes and how to read them |

## Cloud provisioning

`deploy/<provider>/` scripts are thin: their only job is getting a GPU box
with Docker + the NVIDIA runtime running, then the same `./llmstack up`
takes over. Each has its own README with cost notes.

- [`deploy/azure/`](deploy/azure/README.md)
- [`deploy/aws/`](deploy/aws/README.md)
- [`deploy/runpod/`](deploy/runpod/README.md)
- [`deploy/vastai/`](deploy/vastai/README.md)
- [`deploy/onprem/install.sh`](deploy/onprem/install.sh) — bare metal / already-provisioned box

## Repo layout

```
stack.yaml               single source of truth — edit this, nothing else
versions.env             pinned container image tags
.env.example              secrets template (copy to .env, gitignored)

scripts/                  schema.py (validation), render.py (config -> generated/), CLI helpers
llmstack                  CLI entrypoint (validate, render, up/down, models, keys, backup, ...)

configs/models/           model preset catalog (<org>/<model-id>.yaml)
gateway/                   nginx + litellm Jinja2 templates
observability/             prometheus/alertmanager templates, Grafana dashboards + provisioning
deploy/                    per-cloud provisioning scripts

generated/                 render.py output — never hand-edit, gitignored
data/                      runtime state (model weights, Postgres, Grafana, certs, ...) — gitignored
tests/                     pytest suite for schema.py / render.py / preset catalog
```

## Running the tests

```bash
python -m venv .venv && .venv/bin/pip install -r tests/requirements.txt
.venv/bin/python -m pytest tests/ -q
```

No GPU or Docker required — the suite covers config validation and
template rendering only, not live container orchestration.
