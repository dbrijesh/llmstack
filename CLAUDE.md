# llm-stack — operational notes

Self-hosted LLM stack (vLLM + LiteLLM gateway + Open WebUI + Grafana), deployed to a
live AWS EC2 instance. **This instance is currently running and billing** — use
`deploy/aws/teardown.sh` when done to stop charges.

## Live deployment

- **Instance**: `g4dn.xlarge` (1x T4 16GB), region `us-east-1`, IP `18.235.60.53`
- **AWS CLI profile**: `brijesh` — always `export AWS_PROFILE=brijesh` before AWS calls.
  On git-bash/Windows, also `export MSYS_NO_PATHCONV=1` for calls with leading-slash args.
- **SSH**: `ssh -i deploy/aws/.state/llm-stack-key.pem ubuntu@18.235.60.53`
- **Teardown**: `deploy/aws/teardown.sh` — verified correct (tag-based discovery of
  instance/SG/EIP, both EBS volumes have `DeleteOnTermination=true`).

## URLs

| Service | URL | Notes |
|---|---|---|
| Open WebUI | `https://18.235.60.53/` | main chat UI |
| LiteLLM admin UI | `https://18.235.60.53:8443/ui/` | **dedicated port** — do not try `/ui` on 443, see gotcha below |
| Grafana | `https://18.235.60.53/grafana/` | |
| API gateway (OpenAI-compatible) | `https://18.235.60.53/v1/` | LiteLLM proxy |
| Health check | `https://18.235.60.53/healthz` | |

TLS is self-signed (`stack.yaml: stack.tls.mode: self-signed`). The cert's SAN includes
both `llm.internal.example.com` (placeholder domain) and the real IP `18.235.60.53` —
it was regenerated mid-session to add the IP SAN, since clients connecting by bare IP
need it there to pass hostname verification. A local copy for trusting from Node tools
(e.g. `NODE_EXTRA_CA_CERTS`) lives at `E:\LLMStack\llm-stack-cert.pem`.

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

## Not yet done / open items

- Rate-limiter non-enforcement finding from earlier investigation (nginx) — documented,
  non-blocking, not revisited since.
- Whether to fold the live-instance-only fixes above back into
  `deploy/aws/user-data.sh` / `provision.sh` so a fresh deploy reproduces them
  automatically (currently they only exist as manual patches applied to the running
  instance's `stack.yaml`/DB — a from-scratch redeploy would need to reapply items
  2–6 above by hand).
