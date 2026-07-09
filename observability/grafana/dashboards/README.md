# Grafana dashboards — provisioned as code

The four JSON files in this directory are loaded automatically by Grafana at
container start (and re-scanned every 30s) via the file provider defined in
`observability/grafana/provisioning/dashboards/dashboards.yml`, which points
at `/var/lib/grafana/dashboards` — bind-mounted from this directory. **No
manual "Import dashboard" step is needed.** Editing a JSON file here and
restarting (or waiting ~30s for `updateIntervalSeconds`) is enough to update
what's shown in Grafana. They land in the "LLM Stack" folder.

Do not use the Grafana UI to edit these dashboards and save — `allowUiUpdates:
true` means UI edits are allowed, but they'll only persist in Grafana's own
DB, not back to these files, and can be clobbered by the next file-provider
sync if the JSON here changes. Edit the JSON, not the UI, if you want changes
to stick around after a redeploy.

## Dashboards

| File | UID | Purpose |
|---|---|---|
| `llm-usage.json` | `llm-usage` | Requests/tokens/spend/latency/error rate by model, key, team |
| `vllm-inference.json` | `vllm-inference` | Per-vLLM-instance scheduler/cache/throughput/latency, `$model` variable |
| `gpu-system.json` | `gpu-system` | DCGM GPU metrics + node_exporter host metrics, `$gpu` variable |
| `stack-health.json` | `stack-health` | Service up/down matrix, cAdvisor container CPU/mem, nginx |

## Datasource UIDs

Dashboards reference datasources by fixed UID (Grafana 11 object form, e.g.
`{"type": "prometheus", "uid": "prometheus"}`), matching
`observability/grafana/provisioning/datasources/datasources.yml`:

- `prometheus` — Prometheus, used by nearly every panel.
- `postgres-litellm` — Postgres pointed at LiteLLM's database; used for raw
  SQL panels against `LiteLLM_SpendLogs` (spend/token/team breakdowns) and
  `LiteLLM_VerificationToken` (active key counts) in `llm-usage.json`. Those
  panels use Grafana's `$__timeFilter("startTime")` macro so they respect the
  dashboard time picker. Table/column names are quoted (`"LiteLLM_SpendLogs"`,
  `"startTime"`) because LiteLLM's Prisma schema uses camelCase identifiers,
  which Postgres otherwise folds to lowercase and fails to match.

## If a panel is empty: metric names are version-sensitive

Metric names for vLLM and LiteLLM can shift between releases. If a panel
shows "No data":

1. Check the pinned image tag in `versions.env` (`VLLM_IMAGE`,
   `LITELLM_IMAGE`, `GRAFANA_IMAGE`).
2. Curl the target's own `/metrics` endpoint and diff against what the panel
   queries:
   - vLLM: `curl http://vllm-<model-id>:8000/metrics | grep vllm:` — this
     repo's panels assume the `vllm:*` metric family documented in vLLM's
     0.6–0.8 release line (`vllm:num_requests_running`,
     `vllm:num_requests_waiting`, `vllm:num_requests_swapped`,
     `vllm:gpu_cache_usage_perc`, `vllm:gpu_prefix_cache_hit_rate`,
     `vllm:time_to_first_token_seconds`, `vllm:time_per_output_token_seconds`,
     `vllm:e2e_request_latency_seconds`, `vllm:prompt_tokens_total`,
     `vllm:generation_tokens_total`, `vllm:num_preemptions_total`). Some
     forks/versions rename or drop histograms — adjust the panel's PromQL
     `expr` to match what you actually see.
   - LiteLLM: `curl http://litellm:4000/metrics | grep litellm_` — panels
     assume the standard proxy metric names for the main-v1.67 family
     (`litellm_requests_metric_total`, `litellm_total_tokens`,
     `litellm_llm_api_latency_metric_bucket`, `litellm_spend_metric_total`,
     `litellm_proxy_total_requests_metric_total`,
     `litellm_proxy_failed_requests_metric_total`).
   - DCGM: `curl http://dcgm-exporter:9400/metrics | grep DCGM_FI_DEV` —
     panels assume `DCGM_FI_DEV_GPU_UTIL`, `DCGM_FI_DEV_GPU_TEMP`,
     `DCGM_FI_DEV_FB_USED`/`_FB_FREE`, `DCGM_FI_DEV_POWER_USAGE`,
     `DCGM_FI_DEV_SM_CLOCK`, and a `gpu` label for per-device filtering.
3. Fix the `expr` in the JSON file (not through the UI — see above) and let
   the file provider pick it up.

## Known limitation: nginx 4xx/5xx

`nginx-prometheus-exporter` reads nginx's `stub_status` module, which only
exposes connection counters (`nginx_connections_active/accepted/handled`) and
a single total request counter (`nginx_http_requests_total`) — **no
per-status-code breakdown**. `stack-health.json`'s "Request failure rate"
panel therefore uses LiteLLM's own failure counters
(`litellm_proxy_failed_requests_metric_total` /
`litellm_proxy_total_requests_metric_total`) as a practical proxy for
request-level failures, since nearly all client traffic flows through nginx
to LiteLLM. This won't catch failures nginx generates before a request
reaches LiteLLM (TLS errors, nginx-layer rate-limit 429s). Getting real nginx
status-code metrics would require switching to log-based scraping (e.g.
`nginx-log-exporter` / promtail+Loki parsing the access log) or nginx-plus's
paid API module — out of scope here.

## Known limitation: container restart counts

`kube_pod_container_status_restarts_total` is a Kubernetes-only metric and
doesn't exist under plain Docker + cAdvisor. `stack-health.json` uses
`time() - container_start_time_seconds` as a best-effort restart proxy (a
value that resets near zero between refreshes implies a restart happened)
plus the up/down matrix built from `up{}`. For exact restart counts, use
`docker inspect <container> --format '{{.RestartCount}}'`.
