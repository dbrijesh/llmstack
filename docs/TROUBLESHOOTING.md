# Troubleshooting

## Start here

```bash
./llmstack status      # which containers are up/healthy/restarting
./llmstack logs <svc>  # tail one service's logs
```

Container names match `stack.yaml` model `id`s prefixed with `vllm-`
(e.g. `vllm-qwen3-4b`), plus fixed names: `nginx`, `litellm`, `postgres`,
`redis`, `grafana`, `prometheus`, `alertmanager`, `open-webui`, `ollama`,
`loki`, `promtail`, plus exporters (`node-exporter`, `dcgm-exporter`,
`cadvisor`, `nginx-exporter`, `postgres-exporter`).

## `./llmstack validate` fails

The error message is meant to be actionable — it names the exact field and
why. Common ones:

- `default_model 'X' is not an enabled model id` — `gateway.litellm.default_model`
  must match a `models[].id` entry that has `enabled: true`.
- GPU index out of range — a model's `gpus:` list references an index ≥
  `hardware.gpus`. Either fix the index or set `hardware.gpus` correctly
  (or leave it `auto`).
- VRAM overcommit warning — the sum of `vram.weights_gb` (plus KV cache
  estimate) for models sharing a GPU exceeds `hardware.gpu_memory_gb`. Set
  `hardware.gpu_memory_gb: null` to skip this check if you know your setup
  better than the estimate, or reduce `gpu_memory_utilization`/`max_model_len`.

## `./llmstack up` — nginx won't start

Almost always a missing/bad TLS cert. `./llmstack up` runs `scripts/tls.sh`
first specifically to prevent this, but if you bypassed it or edited
`stack.yaml`'s `tls.mode` without re-running:

```bash
scripts/tls.sh
./llmstack logs nginx
```

Look for `cannot load certificate "/etc/nginx/certs/fullchain.pem"` — means
`data/nginx/certs/` is empty or the mode is `byo` with a bad `cert_path`/
`key_path`. See `docs/SECURITY.md`'s TLS section.

## A `vllm-*` container is stuck/restarting

```bash
./llmstack logs vllm-<id>
```

Common causes, roughly in order of frequency:

- **Still downloading weights.** First boot of a large model can take a
  long time. Check `data/models/` growing in size, or pre-pull with
  `./llmstack models pull <preset>` before enabling it.
- **OOM / CUDA out of memory.** The log shows an explicit CUDA OOM error
  from vLLM's allocator. Lower `gpu_memory_utilization`, `max_model_len`,
  or `max_num_seqs` in the preset's `overrides:` in `stack.yaml`, or check
  whether another model is sharing the same GPU and leaving too little
  headroom (`render` warns about this — re-run `./llmstack render` to see
  the warning again).
- **Gated model, no/invalid `HF_TOKEN`.** Log shows a 401/403 from
  Hugging Face. Confirm `HF_TOKEN` in `.env` is set and that your HF
  account has accepted that model's license on huggingface.co.
- **`trust_remote_code` needed but false.** Some model families (GLM,
  some DeepSeek variants) require custom modeling code. If the preset's
  `trust_remote_code: false` and vLLM errors about an unrecognized
  architecture, check the preset — this should already be set correctly
  for presets shipped in `configs/models/`, but double check if you wrote
  a new one.
- **Healthcheck timing out on an otherwise-fine container.** Very large
  models can take longer to become ready than the default healthcheck
  start period. `render.py` scales the healthcheck's `start_period`
  with `vram.weights_gb` (see `MIN_START_PERIOD_S`/`SECONDS_PER_GB` in
  `scripts/render.py`) — if it's still not enough for your storage speed,
  that's a render.py constant to bump, not a `stack.yaml` setting.

## GPU not visible inside the container

```bash
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi
```

If this fails outside of llm-stack entirely, it's an NVIDIA Container
Toolkit / driver issue, not this stack — re-run `./llmstack preflight`, or
check `nvidia-smi` on the bare host works at all first.

If bare-host `nvidia-smi` and the above `docker run` both work but a
specific `vllm-*` container still can't see its GPU, check that container's
`gpus:` list in `stack.yaml` against actual host GPU indices (`nvidia-smi -L`),
and remember: inside the container, CUDA always renumbers visible GPUs
starting at 0 regardless of the host index you assigned — this is expected
and vLLM's flags in the rendered compose file already account for it via
`device_ids` scoping.

## `./llmstack test` fails

The smoke test hits `/healthz`, then a non-streaming and streaming chat
completion through the full path. Failure at each stage tells you where to
look:

- **`/healthz` fails** — nginx itself isn't up. See the nginx section above.
- **Chat completion fails with 401/403** — bad `LITELLM_MASTER_KEY` in
  `.env`, or it doesn't match what LiteLLM was started with (if you
  changed it, `./llmstack restart litellm`).
- **Chat completion fails with 404 model not found** — `gateway.litellm.default_model`
  doesn't match an actually-running vLLM container's `served_model_name`.
  Check `./llmstack status` for that model's container.
- **Chat completion fails with 502/504** — LiteLLM couldn't reach the
  backing vLLM container (still starting, crashed, or wrong internal
  hostname/port — shouldn't happen with unmodified `generated/litellm-config.yaml`,
  re-run `./llmstack render` if you hand-edited it, which you shouldn't).
- **Streaming test fails but non-streaming passes** — check nginx's
  `proxy_buffering off` survived any manual nginx changes (it's required
  for SSE to work at all through the proxy); if you didn't hand-edit
  `nginx.conf.j2`, this shouldn't regress.

## Open WebUI can't reach any models

Check `WEBUI_LITELLM_KEY` in `.env` is set to a real virtual key (see
QUICKSTART step 8) and that you ran `./llmstack restart open-webui` after
setting it. An empty/placeholder key means Open WebUI has no working
credential to call LiteLLM with.

## Grafana dashboards are empty / panels show "No data"

1. Confirm the underlying exporter/service is actually up:
   `./llmstack status`.
2. Check the datasource: Grafana → Connections → Data sources → both
   `prometheus` and `postgres-litellm` should show green "Data source is
   working" on Test.
3. Metric names drift between versions (vLLM and LiteLLM especially — see
   `observability/grafana/dashboards/README.md`). Curl the raw metrics
   endpoint directly to compare against what a panel's query expects:
   ```bash
   docker compose -f generated/docker-compose.yaml --project-directory . exec vllm-<id> curl -s localhost:8000/metrics | grep vllm:
   ```
4. Postgres-backed panels (LLM Usage dashboard) show nothing until at
   least one request has actually gone through LiteLLM — they query
   `LiteLLM_SpendLogs`, which only has rows after real traffic.

## Alertmanager not sending notifications

`observability.alertmanager: true` must be set and rendered/applied. Check
`ALERTMANAGER_SLACK_WEBHOOK_URL`/`ALERTMANAGER_EMAIL_TO` in `.env` are
actually filled in (both blank = Alertmanager runs but has nowhere to
route to). Check the Alertmanager UI (proxied at nothing by default — use
`docker compose ... exec` or a temporary `docker compose ... port
alertmanager 9093` port-forward for direct access, since it isn't exposed
through nginx) for firing/pending alerts and delivery errors.

## `./llmstack restore` — after restoring, LiteLLM/Grafana look wrong

Restore stops and replaces service data, so make sure you restarted the
affected services after restore completes (`backup.sh restore` does this
automatically — if you ran the underlying steps manually instead, finish
with `./llmstack restart`).

## Still stuck

Re-render from a clean slate (safe — `generated/` is fully derived):

```bash
rm -rf generated/*
./llmstack validate && ./llmstack render
```

If `render` itself throws a Python traceback (not a clean validation
error), that's a bug in `scripts/render.py` or a template — include the
full traceback and your `stack.yaml` when reporting it.
