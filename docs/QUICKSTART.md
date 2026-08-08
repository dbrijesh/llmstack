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

## 10. Fine-tuning (optional)

Self-serve LoRA fine-tuning is off by default (`finetune.enabled: false` in
`stack.yaml`). To turn it on:

1. In `stack.yaml`'s `finetune:` section, set `enabled: true` and check
   `base_model` references an enabled `models[].id` you actually want to
   fine-tune (ships pointing at `qwen3-4b`).
2. `./llmstack validate && ./llmstack render` — same as any other config
   change.
3. `./llmstack build finetune` — this service is Dockerfile-built (frontend
   npm build + Python/CUDA runtime image), not a prebuilt image pull, so it
   needs an explicit build the first time and after any code change under
   `finetune/`.
4. `./llmstack up finetune` (or just `./llmstack up`, which brings up every
   enabled profile including `finetune`).

It's reachable at `https://<your-domain>/finetune/`. Read
`docs/SECURITY.md`'s "Fine-tuning" section before enabling this on anything
but a trusted, single-operator box — the service mounts the Docker socket to
pause/resume the base model's GPU during a run.

**How it works**: starting a run pauses the base model's vLLM container,
waits for its GPU memory to actually free, runs a 4-bit QLoRA fine-tune as a
subprocess (train/val data via JSONL upload or a Hugging Face dataset id),
streams live loss charts over SSE, then resumes the base model and hot-loads
the finished adapter into it (`POST /v1/load_lora_adapter`) and registers it
in LiteLLM (`POST /model/new`) — no manual redeploy step. It shows up as
`ft-<run-name>` in Open WebUI's model dropdown as soon as the run succeeds.
While a run is training, the base model is unavailable for normal chat.

**Data layout**: datasets/checkpoints/adapters live under
`data/finetune/{datasets,checkpoints,adapters}/` (paths configurable via
`finetune.storage` in `stack.yaml`), the job database at
`data/finetune/db/finetune.sqlite3`. Unlike Grafana/Prometheus, this
service's own Dockerfile doesn't set a non-root `USER`, so it runs as root
inside the container and — unverified against a real fresh volume, flag this
if you hit a permissions error — likely does not need the
`chown data/<service>` step those two services require.

**Not yet live-verified**: this feature has been built and unit/type-checked
but not yet run end-to-end against a live GPU (see the repo's internal
planning notes for the outstanding feasibility spike) — expect to debug real
VRAM/timing issues the first time you actually kick off a run, the same way
gotcha #13 in `CLAUDE.md` was a real tuning exercise for colocating models.

## 11. AWS Bedrock frontier model (optional)

LiteLLM can route to a real cloud model (e.g. Claude Sonnet via AWS Bedrock)
alongside your self-hosted vLLM models — either as a manual choice, or
automatically when a local model's `context_window_fallbacks`/`fallbacks`
kick in (see "How it works" below). Off by default (`external_models[].enabled:
false` in `stack.yaml`). To turn it on:

1. In AWS's Bedrock console (the target account/region), request/accept model
   access for the Anthropic model you want — this is a one-time, manual,
   per-account step; the API returns an access-denied error until it's done.
2. Add real credentials to `.env`: `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`
   under the "AWS Bedrock" section. These are live, billable AWS credentials —
   treat them with the same care as `LITELLM_MASTER_KEY` (see `docs/SECURITY.md`).
3. In `stack.yaml`'s `external_models:` list, set `enabled: true` on the
   `bedrock-claude-sonnet` entry (or add your own) and confirm `bedrock_model_id`
   is the exact id your account/region actually has access to — it is **not**
   validated against AWS at render time, only referenced by name.
4. Optionally set `gateway.litellm.frontier_fallback_model` to that entry's
   `id` — this makes every enabled local model automatically reroute to it
   when a request's context overflows the local model's window, or when the
   local backend errors. Leave it `null` to expose the Bedrock model without
   any automatic routing (clients can still request it directly by id).
5. `./llmstack validate && ./llmstack render && ./llmstack up` — same as any
   other config change; LiteLLM itself needs a restart to pick up the new
   `AWS_...` env vars (`--force-recreate --no-deps litellm`, see CLAUDE.md
   gotcha #5 if you're not already re-upping the whole stack).

**How it works**: this is LiteLLM's own `context_window_fallbacks`/`fallbacks`
mechanism, not a custom router — it's declarative, not content-aware (it
doesn't classify "this prompt needs a smarter model", only "this request is
too big" or "the backend errored"). Real per-request cost accounting comes
from `model_info.input_cost_per_token`/`output_cost_per_token`, set from
`external_models[].pricing` — this is what lets the platform console (below)
show a real $ figure for what you saved by not routing everything to the
frontier model.

**Not yet live-verified**: the Bedrock call itself and the fallback-trigger
path need a real AWS account with model access granted — build/config was
verified structurally (schema validation, rendered LiteLLM config, a local
FastAPI smoke test against synthetic data), not against a live Bedrock
endpoint.

## 12. Platform console (optional)

A read-only dashboard at `/console/` showing spend, cache hit rate, GPU
utilization, gateway latency, per-model fleet stats, the actual configured
routing/fallback policy, team budgets, and — when section 11's
`frontier_fallback_model` is set — real dollars saved vs. always calling the
frontier model. Off by default (`console.enabled: false`). To turn it on:

1. In `stack.yaml`'s `console:` section, set `enabled: true`. `refresh_interval_s`
   controls how often the frontend polls (default 5s).
2. `./llmstack validate && ./llmstack render`.
3. `./llmstack build console` — Dockerfile-built (frontend npm build + Python
   runtime image), same as `finetune`, needs an explicit build the first time
   and after any code change under `console/`.
4. `./llmstack up console` (or `./llmstack up`, which brings up every enabled
   profile including `console`).

It's reachable at `https://<your-domain>/console/`. No fine-tuning-style
Docker-socket mount here — this service only makes outbound HTTP calls to
LiteLLM's admin API and Prometheus's query API, both already running as part
of this stack. It holds `LITELLM_MASTER_KEY` server-side (never sent to the
browser) to call LiteLLM's `/spend/logs`, `/model/info`, and `/team/list`
endpoints — same trust level as the LiteLLM admin UI itself, see
`docs/SECURITY.md`.

Every number shown is derived from real data this stack already collects —
LiteLLM's own spend logs/team budgets and Prometheus's GPU/latency metrics —
none of it is simulated. If `frontier_fallback_model` isn't configured, the
savings figures show `—`/`$0` rather than erroring.

## What's next

- `docs/SIZING.md` — pick which models actually fit your hardware
- `docs/ADMIN.md` — day-2 operations: adding models, managing keys/budgets,
  backup/restore, user management
- `docs/SECURITY.md` — TLS modes, key hygiene, network exposure model
- `docs/TROUBLESHOOTING.md` — common failure modes and how to read them
