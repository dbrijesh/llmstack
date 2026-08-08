# Security

## Network exposure model

**Only nginx is exposed on the host.** Every other service — vLLM, Ollama,
LiteLLM, Postgres, Redis, Grafana, Prometheus, Alertmanager, Open WebUI —
binds to the Docker Compose internal network only and has no
`ports:` mapping to the host. Confirm this at any time with:

```bash
docker compose -f generated/docker-compose.yaml --project-directory . ps
```

Only the `nginx` row should show a host port mapping (`0.0.0.0:80->80`,
`0.0.0.0:443->443`). If your cloud provider's firewall/security group opens
anything else to the internet, that's a misconfiguration outside this
repo's control — see each `deploy/<provider>/README.md` for the exact
rules each provisioning script creates (SSH + http_port/https_port only).

Everything nginx fronts is reachable only through it:

| Path | Backend | Auth |
|---|---|---|
| `/v1/*` | LiteLLM (OpenAI-compatible API) | LiteLLM virtual key (`Authorization: Bearer sk-...`) |
| `/litellm-admin/*` | LiteLLM admin UI | LiteLLM master key |
| `/grafana/*` | Grafana | Grafana login (+ optional edge Basic Auth, see below) |
| `/finetune/*` | Fine-tuning job API + UI (if `finetune.enabled`) | none — trusted-operator-only, see "Fine-tuning" below |
| `/console/*` | Platform console API + UI (if `console.enabled`) | none — trusted-operator-only, same posture as `/finetune/` and Grafana; the backend holds `LITELLM_MASTER_KEY` server-side, see "Platform console" below |
| `/` | Open WebUI | Open WebUI's own account system |
| `/healthz` | nginx itself | none (used by monitoring/load balancers) |

## Secrets

All secrets live in `.env`, which is gitignored (`.gitignore` excludes it
explicitly). `stack.yaml` and everything under `generated/` contain no
secrets — they're safe to commit, share, or put in a support ticket.
`generated/` itself is also gitignored (regenerate it with `./llmstack render`
rather than syncing it) since it's a derived artifact, not source of truth.

Before deploying anywhere real, replace every `changeme` placeholder in
`.env.example`-derived `.env` with a real generated value:

```bash
openssl rand -base64 32   # for LITELLM_MASTER_KEY, LITELLM_SALT_KEY, WEBUI_SECRET_KEY
openssl rand -base64 24   # for POSTGRES_PASSWORD, REDIS_PASSWORD, GRAFANA_ADMIN_PASSWORD
```

`scripts/tls.sh` and `scripts/keys.sh` generate their own secrets
(Grafana Basic Auth password, LiteLLM virtual keys) and print them once —
they are not recoverable from what's stored (Basic Auth is stored as an
`apr1` hash; virtual keys are stored hashed in Postgres by LiteLLM itself).
Save them when printed.

## API key hygiene

`LITELLM_MASTER_KEY` is full admin access to the LiteLLM proxy: it can
create/delete other keys, read spend logs for every team, and call any
model. **Never** put it in a client application, a browser, or hand it to
an end user. It exists for:

- `./llmstack keys create/list/delete` (the CLI shells into the litellm
  container and uses the master key internally — it never leaves the host)
- The LiteLLM admin UI at `/litellm-admin/`
- Break-glass debugging

For every real consumer (a person, a team, an application, Open WebUI
itself) issue a scoped virtual key:

```bash
./llmstack keys create --team my-app --budget 20 --models qwen3-4b --rpm 60 --tpm 200000
```

Virtual keys can be scoped to specific models, given a hard spend budget
(`gateway.litellm.budgets_enabled: true` in `stack.yaml` must be on, which
it is by default), and rate-limited independently of the global
`gateway.rate_limits` defaults. Revoke a compromised key immediately with
`./llmstack keys list` to find its id, then the LiteLLM admin UI or the
`/key/delete` endpoint (see `scripts/keys.sh` for the exact call shape).

Rotate `LITELLM_MASTER_KEY` periodically: update `.env`, then
`./llmstack restart litellm`. This does not invalidate already-issued
virtual keys — they're independent secrets stored in Postgres.

## TLS

Controlled by `stack.yaml`'s `stack.tls.mode`:

- **`self-signed`** (default) — `scripts/tls.sh` generates a self-signed
  cert on first `./llmstack up`. Fine for internal/private networks and
  testing; browsers and strict HTTP clients will warn/refuse without
  `-k`/`insecure` flags or trusting the cert manually. Not appropriate for
  anything reachable from the public internet with real users.
- **`letsencrypt`** — requires `stack.tls.email` set and `stack.domain`
  to be real, publicly-resolving DNS pointed at this host, with
  `http_port: 80` reachable from the internet (HTTP-01 challenge).
  `./llmstack up` first boots nginx on a bootstrap self-signed cert (nginx
  cannot start with no cert file at all), then run:
  ```bash
  scripts/tls.sh --finalize
  ```
  to obtain the real certificate and hot-reload nginx. Let's Encrypt certs
  expire every 90 days — put `scripts/tls.sh --finalize` on a cron/systemd
  timer (e.g. weekly) to renew; certbot no-ops if the existing cert isn't
  close to expiry.
- **`byo`** — set `stack.tls.cert_path`/`key_path` to a fullchain/privkey
  pair already on disk (e.g. from your org's internal CA). Copied into
  `data/nginx/certs/` on every `./llmstack up`.
- **`off`** — plain HTTP. Only ever use this behind another TLS-terminating
  layer you control (an internal load balancer, a cloud provider's own
  proxy such as RunPod's/Vast.ai's port proxy — see those
  `deploy/<provider>/README.md` for why `off` is often the right choice
  there), never directly on the internet.

## IP allowlisting and rate limiting

`security.ip_allowlist` in `stack.yaml` (empty by default = allow all)
renders an nginx `allow`/`deny` list at the edge — set it to your office
CIDR, VPN range, or specific client IPs to restrict who can reach the
stack at all, independent of API keys.

`security.edge_rate_limit_rps` sets a per-client-IP requests/second cap at
nginx (separate from and in front of LiteLLM's own per-key `rpm`/`tpm`
budgets) — a blunt instrument against basic abuse/scraping, not a
substitute for real key-based rate limiting.

## Grafana

Grafana has its own login (`GRAFANA_ADMIN_USER`/`GRAFANA_ADMIN_PASSWORD`
from `.env`). If you want a second layer at the edge (useful if you've set
`ip_allowlist` to something broad and want defense in depth), set
`security.grafana_basic_auth: true` in `stack.yaml` — `scripts/tls.sh`
generates a random Basic Auth password on next `./llmstack up` and prints
it once.

## Fine-tuning (`finetune.enabled: true`)

The `finetune` service mounts `/var/run/docker.sock` read-write into its own
container so it can stop the base model's vLLM container before a training
run (freeing GPU memory) and restart it afterward. **This is a real
tradeoff**: docker.sock access is broadly equivalent to root on the host —
anything with it can start, stop, or exec into any container, not just the
ones this feature needs.

Mitigations:

- `finetune/app/gpu_control/docker_ctl.py` only ever targets container names
  read from the `PAUSE_MODEL_CONTAINERS` env var, which is rendered by
  `scripts/render.py` from `stack.yaml`'s `finetune.pause_models` (or
  auto-derived from models sharing `finetune.gpus`) — never from a request
  body, dataset content, or any other user-controlled input. There is no code
  path that lets an API caller name an arbitrary container.
- The `finetune` service is gated behind its own `finetune` Compose profile
  and `stack.yaml`'s `finetune.enabled: false` default — it does not run,
  and the socket is not mounted, unless explicitly turned on.
- Like the fine-tuning UI itself, there is no additional auth layer beyond
  whatever nginx-level protections you've already set (`security.ip_allowlist`,
  edge rate limiting) — treat `/finetune/` as trusted-operator-only, the same
  posture as Grafana and the LiteLLM admin UI. Do not expose it to untrusted
  users; a compromised `/finetune/` API is a compromised host.

If this tradeoff isn't acceptable for your environment, leave
`finetune.enabled: false` (the default) — nothing about the rest of the stack
depends on it.

## Platform console (`console.enabled: true`)

The `console` service holds `LITELLM_MASTER_KEY` server-side (mounted as an
env var, never sent to the browser) so it can call LiteLLM's admin API
(`/spend/logs`, `/model/info`, `/team/list`) to build the dashboard — the
same trust level as the LiteLLM admin UI itself. Unlike `finetune`, it does
**not** mount `/var/run/docker.sock` and makes no calls that create, delete,
or modify anything — every request it makes upstream (to LiteLLM and to
Prometheus) is read-only.

Like `/finetune/`, there is no additional auth layer beyond whatever
nginx-level protections you've already set (`security.ip_allowlist`, edge
rate limiting) — treat `/console/` as trusted-operator-only. Anyone who can
reach it can see spend data, team budgets, and the configured routing policy
for every team on the proxy, so don't expose it to untrusted users.

## AWS Bedrock (`external_models[].provider: bedrock`)

`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` in `.env` (used when an
`external_models[]` entry with `provider: bedrock` is enabled) are real,
billable AWS credentials, not a stack-local secret — treat them with the
same care as `LITELLM_MASTER_KEY`. Anything with access to `.env` can incur
real AWS charges and call any Bedrock model those credentials have access
to, not just the one configured in `stack.yaml`. Scope the IAM
user/role behind these keys to `bedrock:InvokeModel`/`bedrock:InvokeModelWithResponseStream`
on the specific model ARN(s) you intend to use, rather than granting broad
Bedrock access.

## Data at rest

Model weights, Postgres data, Grafana state, and Open WebUI's SQLite/state
live under `data/` at the repo root (bind-mounted into containers), not in
named Docker volumes — this makes `./llmstack backup` (a plain tar +
`pg_dump`) sufficient and makes the data visible/auditable on the host
filesystem. None of it is encrypted at rest by this stack — if that's a
requirement, use disk-level encryption (LUKS, cloud provider's
encrypted-volume option) on the underlying host/volume.

## Reporting

This is a self-hosted stack you operate — there's no vendor to report
vulnerabilities to. Treat `llm-stack-spec.md`, `stack.yaml`, and this repo
as your own infrastructure code: review changes the same way you'd review
any other production infra change before deploying.
