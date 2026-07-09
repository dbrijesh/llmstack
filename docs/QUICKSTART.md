# Quickstart

Get llm-stack running end-to-end on a single Linux GPU host. For cloud
GPU provisioning first, see `deploy/<provider>/README.md` — this guide
picks up once you have a Linux box with an NVIDIA GPU (bare metal, on-prem,
or already-provisioned cloud instance).

## 0. Requirements

- Ubuntu 22.04 or 24.04 (other distros likely work but `./llmstack preflight`
  only automates these two)
- An NVIDIA GPU with a recent driver, or a fresh box where you're happy to
  let preflight install one
- A user in the `docker` group (or root)
- Outbound internet access (to pull container images and model weights from
  Hugging Face)

## 1. Clone and check prerequisites

```bash
git clone <your-fork-or-repo-url> llm-stack
cd llm-stack
./llmstack preflight
```

`preflight` checks/installs: NVIDIA driver, Docker Engine, the Docker
Compose v2 plugin, and the NVIDIA Container Toolkit. It's idempotent — safe
to re-run. If it installs the NVIDIA driver for the first time, it will ask
you to reboot and re-run.

## 2. Configure secrets

```bash
cp .env.example .env
```

Edit `.env` and fill in at minimum:
- `HF_TOKEN` — required for gated models (Gemma, Llama, some DeepSeek/GLM
  checkpoints). Get one at https://huggingface.co/settings/tokens
- `LITELLM_MASTER_KEY`, `LITELLM_SALT_KEY` — generate with
  `openssl rand -base64 32` each
- `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`,
  `WEBUI_SECRET_KEY` — generate with `openssl rand -base64 24` each

`.env` is gitignored. Never commit it.

## 3. Configure the stack

Everything structural lives in `stack.yaml` — models, ports, TLS mode,
observability toggles, security policy. Open it and adjust to your
hardware. The shipped default enables `qwen3-4b` (chat) and `bge-m3`
(embeddings) on GPU 0, which fits comfortably on a single 24GB+ GPU. See
`docs/SIZING.md` before enabling anything bigger — it has real VRAM numbers
per preset, not guesses.

For a first run, the defaults are fine as-is. Just check `hardware.gpus`
matches what you actually have (`auto` detects via `nvidia-smi`).

## 4. Validate and render

```bash
./llmstack validate
./llmstack render
```

`validate` runs the full schema — types, cross-field checks (e.g.
`default_model` must reference an enabled model, GPU indices must exist,
VRAM budget warnings if `hardware.gpu_memory_gb` is set), and fails fast
with an actionable message. `render` generates everything under
`generated/` (compose file, LiteLLM config, nginx config, Prometheus
config) from `stack.yaml` + the model presets it references. Never hand-edit
anything under `generated/` — it's overwritten on every render.

## 5. Bring it up

```bash
./llmstack up
```

This also runs `scripts/tls.sh` automatically to bootstrap a TLS cert
(self-signed by default — see `docs/SECURITY.md` for `letsencrypt`/`byo`),
then starts every service whose profile is active based on `stack.yaml`
(inference, gateway, observability, ui).

First boot takes a while: vLLM containers download model weights from
Hugging Face before they report healthy (watch progress with
`./llmstack logs vllm-qwen3-4b`). Subsequent starts are fast — weights are
cached in `data/models/`.

Check status:

```bash
./llmstack status
```

## 6. Smoke test

```bash
./llmstack test
```

This hits `/healthz` through nginx, then does a non-streaming and a
streaming chat completion through the full path
(nginx → litellm → vllm) using the LiteLLM master key. If it passes, the
whole stack is wired correctly end to end.

## 7. Issue a real API key

Never hand out `LITELLM_MASTER_KEY` to users or apps — it's full admin
access to the proxy. Issue scoped virtual keys instead:

```bash
./llmstack keys create --team my-app --budget 20 --models qwen3-4b --rpm 60 --tpm 200000
```

This prints a `sk-...` key. Use it as the `Authorization: Bearer` /
`api_key` value against `https://<your-domain>/v1/...` (OpenAI-compatible
endpoint — works with the `openai` SDK, LangChain, etc. by pointing
`base_url` at `https://<your-domain>/v1`).

## 8. Wire up Open WebUI

If `ui.open_webui.enabled: true` (the default), Open WebUI is already
running at `https://<your-domain>/`. It needs its own LiteLLM virtual key
(kept separate from any end-user keys so you can budget/revoke it
independently):

```bash
./llmstack keys create --team webui --budget 0
```

(`--budget 0` = unlimited.) Paste the resulting key into `.env` as
`WEBUI_LITELLM_KEY`, then:

```bash
./llmstack restart open-webui
```

Visit `https://<your-domain>/`, create the first account (becomes admin
if `ui.open_webui.signup: false`, only the first account can ever sign up
through the UI — see `docs/ADMIN.md` for adding more users).

## 9. Observability

If `observability.grafana: true` (default), Grafana is at
`https://<your-domain>/grafana/` — log in with `GRAFANA_ADMIN_USER` /
`GRAFANA_ADMIN_PASSWORD` from `.env`. Four dashboards are provisioned
automatically (no manual import needed): LLM Usage, vLLM Inference,
GPU/System, Container/Stack Health.

## What's next

- `docs/SIZING.md` — pick which models actually fit your hardware
- `docs/ADMIN.md` — day-2 operations: adding models, managing keys/budgets,
  backup/restore, user management
- `docs/SECURITY.md` — TLS modes, key hygiene, network exposure model
- `docs/TROUBLESHOOTING.md` — common failure modes and how to read them
