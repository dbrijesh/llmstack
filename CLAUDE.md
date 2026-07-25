# llm-stack — operational notes

Self-hosted LLM stack (vLLM + LiteLLM gateway + Open WebUI + Grafana).

## Current status (as of 2026-07-25)

**No AWS infra is currently running.** The `g4dn.xlarge` instance described below in
"Previous live deployment" was torn down at some point without this doc being updated
— confirmed via `aws ec2 describe-instances`/`describe-addresses` (profile `brijesh`,
account `940482450403`, `us-east-1`): zero instances, zero Elastic IPs. Nothing is
billing right now. The EC2 key pair `llm-stack-key` still exists in the account.

**In-flight work — branch `awsqwen27`** (pushed to `origin`, not merged, not yet
deployed): adds a `Qwen3.6-27B` model and retargets the deployment at a bigger
instance. Picking back up:

- New preset: `configs/models/qwen/qwen3.6-27b.yaml` — official pre-quantized
  `Qwen/Qwen3.6-27B-FP8` checkpoint (~27GB weights, no runtime quant step needed).
- `stack.yaml` now enables **3 models sharing GPU 0**: `qwen3-6-27b` (id can't contain
  a dot — see gotcha below), `qwen3-4b`, `bge-m3`. `gpu_memory_utilization` was
  re-split `0.70 / 0.20 / 0.06` to sum under 1.0 across all three (independent vLLM
  processes, not aware of each other's allocation — `./llmstack render` warns about
  this by design, that warning is expected, not a bug).
- Dropped the `dtype: float16` overrides on `qwen3-4b`/`bge-m3` — those existed only
  because the old T4 (compute capability 7.5) lacks bfloat16 support. The new target
  GPU (L40S, compute capability 8.9) supports bf16 natively.
- `deployment.cloud.instance_type` changed `g4dn.xlarge` → `g6e.xlarge` (1x L40S 48GB),
  `disk_size_gb` bumped `50` → `150` for the added weight footprint.
- `gateway.litellm.default_model` deliberately **left as `qwen3-4b`** — preserves the
  `opencode.json` integration as-is; nothing currently points at the new model by
  default. Point clients at it via `served_model_name: qwen3.6-27b` if you want it.
- Validated locally: `./llmstack validate` (OK, 5 presets / 3 enabled) and
  `./llmstack render` (OK, 3 vLLM services rendered) both pass.
- **Not done yet**: actually running `deploy/aws/provision.sh` to launch the
  `g6e.xlarge` box — this was paused pending explicit go-ahead, since it starts real
  billing (~$1.86/hr on-demand, ~$1,340/mo if left running 24/7). Next step when
  resuming: confirm the go-ahead, run `provision.sh`, then the standard
  `scp .env stack.yaml` → SSH → `./llmstack preflight && ./llmstack render && ./llmstack up`
  flow. Budget ~20-35 min end-to-end, dominated by the ~37GB combined model download
  (27GB FP8 + 8GB + 2GB) from Hugging Face — not the instance boot itself. Before
  SSHing in, double check the local `.pem` at `deploy/aws/.state/llm-stack-key.pem`
  still matches the `llm-stack-key` pair in AWS (the pair itself survived the prior
  teardown; only the instance/SG/EIP were destroyed).
- A GitHub PR is not open yet — link was offered (`.../pull/new/awsqwen27`) but the
  user hasn't asked for it to be created.

## AWS access

- **AWS CLI profile**: `brijesh` — always `export AWS_PROFILE=brijesh` before AWS calls.
  On git-bash/Windows, also `export MSYS_NO_PATHCONV=1` for calls with leading-slash args.
- **SSH** (once provisioned): `ssh -i deploy/aws/.state/llm-stack-key.pem ubuntu@<new-ip>`
- **Teardown**: `deploy/aws/teardown.sh` — verified correct (tag-based discovery of
  instance/SG/EIP, both EBS volumes have `DeleteOnTermination=true`). Use it once done
  with any redeploy to stop charges.

## Previous live deployment (torn down, kept for reference)

- **Instance**: `g4dn.xlarge` (1x T4 16GB), region `us-east-1`, IP `18.235.60.53`
  (no longer live — IP is not stable across redeploys unless the same Elastic IP is
  re-associated, and it wasn't retained).

## URLs

Pattern only — no live instance to hit right now. Once redeployed, substitute the new
Elastic IP for `<ip>` below (nginx/TLS layout is unchanged by the `awsqwen27` work):

| Service | URL | Notes |
|---|---|---|
| Open WebUI | `https://<ip>/` | main chat UI |
| LiteLLM admin UI | `https://<ip>:8443/ui/` | **dedicated port** — do not try `/ui` on 443, see gotcha below |
| Grafana | `https://<ip>/grafana/` | |
| API gateway (OpenAI-compatible) | `https://<ip>/v1/` | LiteLLM proxy |
| Health check | `https://<ip>/healthz` | |

TLS is self-signed (`stack.yaml: stack.tls.mode: self-signed`). The cert's SAN previously
included both `llm.internal.example.com` (placeholder domain) and the old IP
`18.235.60.53` — **it will need regenerating with the new Elastic IP's SAN** once
redeployed, same reasoning as before: clients connecting by bare IP need it in the SAN
to pass hostname verification. A local copy for trusting from Node tools (e.g.
`NODE_EXTRA_CA_CERTS`) lives at `E:\LLMStack\llm-stack-cert.pem` — this is now stale
too and should be refreshed after the next deploy.

Credentials (master key, Grafana admin password, DB passwords, virtual LiteLLM keys)
live in `.env` — never duplicated here. `WEBUI_LITELLM_KEY` in `.env` is the key Open
WebUI itself uses against LiteLLM.

## opencode integration

`E:\hw\opencode.json` is configured with a custom `@ai-sdk/openai-compatible` provider
pointed at `https://18.235.60.53/v1`, using a dedicated LiteLLM virtual key
(`key_alias: opencode-cli`). It declares an explicit `"limit": {"context": 16384,
"output": 4096}` on the `qwen3-4b` model — opencode can't autodetect context limits for
custom providers, so without this it defaults to requesting far more output than the
model supports and immediately overflows. `NODE_EXTRA_CA_CERTS` must point at
`llm-stack-cert.pem` for the self-signed cert to be trusted (`$env:NODE_EXTRA_CA_CERTS`
in PowerShell).

## Known gotchas (found and fixed this session)

1. **LiteLLM's admin UI can't be reverse-proxied under a subpath.** It's a prebuilt
   Next.js app with hardcoded absolute paths (`/auth`, `/ui`, `/sso/...`) that assume it
   owns the whole origin. Fix: it gets its own nginx server block on port `8443`,
   proxied unprefixed. See `gateway/nginx/nginx.conf.j2` for the `proxy_redirect
   http:// https://;` and `Host $http_host` details needed to make its own redirects
   behave correctly behind TLS.

2. **Open WebUI persists `ENABLE_SIGNUP` into its own SQLite `config` table** the
   moment any signup completes, and that DB value silently overrides the env var on
   every later request. If signup starts 403'ing again despite `ENABLE_SIGNUP=true` in
   `stack.yaml`/the container env, the DB flag is almost certainly the cause — patch
   `data['ui']['enable_signup']` in the `config` table directly (see session history)
   rather than fighting the env var. This is also why signup re-locks itself once a
   *real* signup succeeds — that's expected, matching `stack.yaml`'s intended
   `signup: false` steady state.

3. **`edge_rate_limit_rps` default (10, burst 30) is too low for SPA page loads.**
   Open WebUI's initial page load fires 50+ parallel JS chunk requests; hitting the
   burst limit causes scattered 429s on chunk fetches, which the SvelteKit app surfaces
   as a generic **"500: Internal Error"** toast — no actual 500 appears in any service's
   logs, which is the tell. Bumped to `50` (burst 150) in `stack.yaml`. If this error
   recurs, check nginx access logs for 429s on `/_app/immutable/...` before assuming
   it's a backend bug.

4. **LiteLLM virtual keys: `--budget 0` means a hard $0 spending cap**, not
   "unlimited" — every request, including listing models, gets rejected with
   `BudgetExceededError`. Use `max_budget: null` for unlimited. This bit the
   `WEBUI_LITELLM_KEY` key (created per the old `.env` comment's `--budget 0`
   instruction) and caused Open WebUI's model dropdown to be empty.

5. **`./llmstack restart <service>` does not pick up new compose/env config** — it's
   equivalent to `docker restart`, not a recreate. To apply `stack.yaml`/compose
   changes to a single service (without pulling in unrelated profile-gated deps):
   ```
   source scripts/lib.sh
   compose $(active_profiles) up -d --force-recreate --no-deps <service...>
   ```

6. **qwen3-4b's context window is capped by shared T4 VRAM, not by the model.** The
   preset (`configs/models/qwen/qwen3-4b-instruct.yaml`) defaults to `max_model_len:
   32768`, but on this box qwen3-4b shares one 16GB T4 with the `bge-m3` embedding
   model and runs in `float16` (T4 has no bf16 support) — the actual KV-cache pool
   tops out around **16816 tokens**, so `32768` crashes the engine outright at startup
   (clean failure, not silent OOM). Current setting is `max_model_len: 16384` in
   `stack.yaml`, verified stable. Note `gpu_memory_utilization` fixes the KV-cache pool
   size *independent* of `max_model_len` — raising `max_model_len` up to the pool's
   ceiling costs almost no extra VRAM, it only raises the ceiling for a single
   sequence's length. Real fix for more context would be more VRAM (bigger GPU, or
   moving `bge-m3` off this GPU), not further tuning here.

7. Docker Compose `profiles:` — targeting a single service on `compose up` does not
   pull in its profile-gated dependencies unless the profile is also passed; use
   `active_profiles()` from `scripts/lib.sh` rather than guessing `--profile` flags.

8. `models[].id` in `stack.yaml` must be lowercase alphanumeric/dash only — no dots —
   because it becomes a container/service name. This bit `Qwen3.6-27B`: the model id
   is `qwen3-6-27b` while `served_model_name` (what API clients actually request) is
   still `qwen3.6-27b`, set explicitly in the preset. `./llmstack validate` catches
   this with a clear error if you forget.

9. Colocating multiple vLLM containers on the same physical GPU (`gpus: [0]` on more
   than one model) requires manually keeping their `gpu_memory_utilization` fractions
   summing to < 1.0 — each is an independent process with no awareness of the others'
   allocation. `./llmstack render` emits a warning (not an error) whenever it detects
   more than one enabled model sharing a GPU, as a nudge to check the math; it doesn't
   validate the sum itself.

## Not yet done / open items

- **Provision `g6e.xlarge` for the `awsqwen27` branch** — config is committed/pushed,
  validated locally, but `deploy/aws/provision.sh` hasn't been run. See "Current
  status" above for the exact resume point.
- Rate-limiter non-enforcement finding from earlier investigation (nginx) — documented,
  non-blocking, not revisited since.
- Whether to fold the T4-era live-instance-only fixes (gotchas 2–6) back into
  `deploy/aws/user-data.sh` / `provision.sh` so a fresh deploy reproduces them
  automatically — moot for the immediate `g6e.xlarge`/L40S redeploy (gotcha 6 in
  particular was T4-VRAM-specific and doesn't apply to the new GPU), but still
  relevant if a T4-class box gets provisioned again in the future.
