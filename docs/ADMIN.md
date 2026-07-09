# Admin guide

Day-2 operations: adding/removing models, managing keys and budgets,
backup/restore, user management, and general lifecycle commands.

## The core loop

`stack.yaml` is the single source of truth. Every change follows the same
pattern:

```bash
vim stack.yaml
./llmstack validate      # fast fail with an actionable error if something's wrong
./llmstack render        # regenerate generated/ from stack.yaml + presets
./llmstack up             # apply — only touches containers whose config actually changed
```

Never hand-edit anything under `generated/` — it's overwritten on every
`render` and isn't the source of truth.

## Adding a model

1. Check `docs/SIZING.md` for whether it fits your hardware, and whether a
   preset already exists under `configs/models/<org>/<model-id>.yaml`.
2. If no preset exists, copy the closest existing one and adjust
   `hf_repo`, `served_model_name`, `dtype`/`quantization`,
   `tensor_parallel_size`, `max_model_len`, `vram.weights_gb` (be honest —
   this feeds the VRAM-overcommit validator) and `vram.notes`.
3. Add an entry to `stack.yaml`'s `models:` list:
   ```yaml
   - id: my-new-model
     preset: org/model-id
     enabled: true
     gpus: [1]          # host GPU index/indices this model gets
     overrides: {}       # optional: override any preset field, e.g. max_model_len
   ```
4. `./llmstack validate && ./llmstack render && ./llmstack up`

A new `vllm-<id>` container is created and starts downloading weights (or
reads them from `data/models/` cache if already pulled via
`./llmstack models pull org/model-id`). Watch it come up:

```bash
./llmstack logs vllm-my-new-model
```

It reports healthy once vLLM's `/health` endpoint responds — expect this to
take minutes to tens of minutes for a large model on first pull.

### Removing a model

Set `enabled: false` (keeps the preset/weights around, just stops serving
it) or delete the entry entirely, then `render && up`. Removing an entry
does not delete `data/models/` — free disk with:

```bash
./llmstack models rm org/model-id
```

### Sharing a GPU between models

Multiple enabled models can list the same GPU index in `gpus:`. This works
— vLLM processes are independent and unaware of each other, so you must
manually make sure their `gpu_memory_utilization` values leave headroom
(e.g. two models on one GPU might use 0.45 each). `render` prints a warning
listing which GPUs are shared as a sanity check every time you render.

## Pre-pulling weights

Downloading on first container start works but blocks that container's
healthcheck for a long time. To pre-stage instead:

```bash
./llmstack models pull qwen/qwen3-32b
```

Downloads straight into `data/models/`, same cache location vLLM containers
read from, no container start required.

## Managing LiteLLM virtual keys

```bash
./llmstack keys create --team my-app --budget 20 --models qwen3-4b,bge-m3 --rpm 60 --tpm 200000
./llmstack keys list
```

- `--budget` is a hard USD spend cap (LiteLLM computes spend from each
  model's token usage using its built-in cost table; for self-hosted
  models this is a relative/soft accounting number, not a real invoice —
  useful for detecting a runaway consumer, not for billing).
- Omitting `--models` allows every enabled model.
- Keys, budgets, and spend are stored in Postgres (`LiteLLM_VerificationToken`
  / `LiteLLM_SpendLogs` tables) — visible in the LLM Usage Grafana dashboard
  and in `/litellm-admin/`.

Revoke a key: find its id via `./llmstack keys list`, then delete it
through `/litellm-admin/` (LiteLLM admin UI, master-key login) — see
`scripts/keys.sh` for the equivalent raw API call if you want to script it.

## Changing gateway defaults

`gateway.litellm.default_model` and `embedding_model` in `stack.yaml`
control what unqualified requests and Open WebUI's RAG embedding calls
route to — must reference an `id` of a currently-enabled model.
`gateway.rate_limits` sets the fallback rpm/tpm for any virtual key that
didn't specify its own. `gateway.litellm.cache: true` turns on
Redis-backed response caching (identical prompt+params -> cached
completion) — disable per-key if you need to if a workload requires
non-deterministic repeats even at temperature 0 (LiteLLM's cache key
includes params, but if you hit issues, this is the first toggle to flip).

## User management (Open WebUI)

Open WebUI's own account system is independent of LiteLLM keys — all
users share the one `WEBUI_LITELLM_KEY` behind the scenes. The **first**
account ever created becomes the Open WebUI admin. After that, if
`ui.open_webui.signup: false` (default), new users must be created by the
admin from Open WebUI's admin panel (`/` → admin settings → Users) rather
than self-signing-up. Set `signup: true` and `render`+`up` if you want open
self-registration (only appropriate on a trusted/internal network, guarded
further by `security.ip_allowlist`).

If you need real per-user cost attribution (not just "everyone shares one
LiteLLM key"), set `gateway.litellm.budgets_enabled: true` (default) and
issue a distinct virtual key per team/user, configuring each as a separate
"connection" in Open WebUI rather than relying on the single
`WEBUI_LITELLM_KEY` — this is a manual per-deployment choice the spec
leaves to the operator, not automated by this CLI.

## Backup and restore

```bash
./llmstack backup                    # writes backups/llm-stack-<timestamp>.tar.gz
./llmstack backup --out /mnt/nas/    # custom destination
./llmstack restore backups/llm-stack-2026-07-01T12-00-00.tar.gz
```

Backs up: Postgres (`pg_dump`, covers LiteLLM spend/keys and, if
`ui.open_webui.postgres_backed: true`, Open WebUI state too), Grafana's
`data/grafana/` directory (dashboards you've edited in-UI, alert state),
and Open WebUI's `data/open-webui/` directory (SQLite DB + uploaded files,
when not Postgres-backed). Does **not** back up model weights
(`data/models/`) — those are reproducible from `configs/models/` + a
re-pull, and are typically far larger than a backup destination wants.

Restore is destructive to current state — it stops the affected services,
replaces their data, and restarts them. Run it on a host you intend to
overwrite.

## Everyday commands

```bash
./llmstack status                    # health matrix — up/healthy/restarting per service
./llmstack logs                      # tail everything
./llmstack logs litellm              # tail one service
./llmstack restart                   # restart everything
./llmstack restart vllm-qwen3-4b     # restart one service
./llmstack down                      # stop everything (data persists under data/)
./llmstack up gateway                # bring up just one profile (inference|gateway|observability|ui)
```

## Observability

Grafana at `/grafana/` has four provisioned dashboards — see
`observability/grafana/dashboards/README.md` for exactly which metrics
back each panel and version-sensitivity notes. Alertmanager (if
`observability.alertmanager: true`) routes to
`observability.alert_webhook_url` (Slack-compatible webhook) and/or
`ALERTMANAGER_EMAIL_TO` in `.env`. Loki (if `observability.loki: true`)
gives you log search in Grafana's Explore view across all containers via
Promtail.

## Scaling notes

- Adding GPUs: update `hardware.gpus` (or leave `auto`), add/enable models
  targeting the new indices, `render`+`up`.
- Multiple replicas of the same model behind LiteLLM for throughput: add a
  second `models:` entry with the same `preset` but a different `id` and
  `gpus`, then LiteLLM's `model_list` will have two deployments mapped to
  the same `served_model_name` — LiteLLM load-balances across them
  automatically (round robin by default).
- Moving to a bigger box or multi-node: this stack targets single-host
  Docker Compose. For genuinely multi-node inference (the largest MoE
  presets), see the "Advanced: multi-node vLLM with Ray" section of
  `docs/SIZING.md` — that's a manual/advanced path outside the standard
  `./llmstack up` flow.
