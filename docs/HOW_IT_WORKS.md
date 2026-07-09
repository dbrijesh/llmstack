# How it works

One idea drives everything: **`stack.yaml` is the only thing you edit.** Every
container, config file, and port mapping is generated from it. Nothing is
hand-maintained.

## The config pipeline

```
stack.yaml  --validate-->  scripts/schema.py   (checks it, fails loudly if wrong)
            --render---->  scripts/render.py   (fills Jinja2 templates)
                                |
                                v
                     generated/docker-compose.yaml
                     generated/litellm-config.yaml
                     generated/nginx.conf
                     generated/prometheus.yml
                     generated/alert.rules.yml
```

`./llmstack validate` and `./llmstack render` do this. `generated/` is
gitignored and disposable — delete it and re-render any time, it's always a
pure function of `stack.yaml` plus the model presets in `configs/models/`.
`./llmstack up` runs render automatically, then calls `docker compose up`.

## A chat request, end to end

```
client (curl / Open WebUI)
   |  HTTPS, Bearer <virtual key>
   v
nginx        - TLS termination, rate limiting, IP allowlist
   |
   v
litellm      - checks the key's budget/rate limit against Postgres,
                picks the backend for the requested model name,
                logs the call, applies Redis response caching
   |
   v
vllm / ollama - runs the actual model, streams tokens back
```

Every hop after nginx stays on an internal Docker network — only nginx
publishes a port on the host. See `docs/SECURITY.md` for the full exposure
model.

## The pieces

| Service | Job |
|---|---|
| **nginx** | The only thing exposed to the internet. TLS, rate limiting, streaming-safe reverse proxy. |
| **litellm** | The gateway. One OpenAI-compatible API in front of every model. Owns virtual keys, per-key budgets/rate limits, and response caching. |
| **vllm** (one container per enabled model) | Serves a single model on the GPU(s) `stack.yaml` assigns it. |
| **ollama** *(optional)* | A second, lighter backend for small/CPU-friendly models, routed through litellm the same way as vllm. |
| **postgres** | litellm's database — virtual keys, budgets, usage. |
| **redis** | litellm's response cache. |
| **open-webui** *(optional)* | A chat UI, talks to litellm like any other client — with its own scoped key. |
| **prometheus + grafana + alertmanager + loki** *(optional)* | Metrics, dashboards, alerts, and log aggregation for everything above. |

Every optional piece is a `profile` in the generated compose file, toggled by
a section in `stack.yaml` (`observability.grafana.enabled`,
`ui.open_webui.enabled`, `ollama.enabled`, ...). Disabled means the service
isn't even rendered — not just stopped.

## Where state lives

Everything a container writes that needs to survive a restart is bind-mounted
under `data/` — model weights, Postgres, Redis, Grafana, Prometheus,
Alertmanager, Loki, Open WebUI, and TLS certs. `data/` is gitignored; it's
what `./llmstack backup` archives and `./llmstack restore` puts back.

## Why one file

Adding a model, opening a port, or switching TLS modes is a `stack.yaml`
edit, `./llmstack validate && ./llmstack render`, `./llmstack up` —
never a hand-edited compose file or nginx config. The same `stack.yaml`
works unchanged whether the host is bare metal, a Docker Compose box, or a
GPU instance you just provisioned with `deploy/azure/provision.sh` (or
aws/runpod/vastai) — the cloud scripts only get you a box with Docker and
the NVIDIA runtime; everything past that point is identical.

## Next

- First deploy: [`docs/QUICKSTART.md`](QUICKSTART.md)
- Picking a model for your hardware: [`docs/SIZING.md`](SIZING.md)
- Day-2 ops (keys, backups, scaling): [`docs/ADMIN.md`](ADMIN.md)
- Network/secrets/TLS: [`docs/SECURITY.md`](SECURITY.md)
- When something breaks: [`docs/TROUBLESHOOTING.md`](TROUBLESHOOTING.md)
