# llm-stack — operational notes

Self-hosted LLM stack (vLLM + LiteLLM gateway + Open WebUI + Grafana).

## Current status (as of 2026-07-26)

**LIVE and billing.** Redeployed on a fresh `g6e.xlarge` instance (1x L40S 48GB),
region `us-east-1`, profile `brijesh`, replacing `qwen3-6-27b` (dense) with
**`qwen3-coder-30b-a3b`** (MoE, FP8) at the user's request, to fix the "chat grays out"
slowness (gotcha #21) at the root — decode speed scales with active params, not total.

- **Instance**: `i-0f3e32ad0b6b4f26d`, Elastic IP `32.193.88.243` (stable — won't
  change unless the EIP is released). Supersedes the torn-down `i-0ac190b2d8c0fbffc` /
  `13.217.184.112`, which itself superseded `18.235.60.53` — all prior IPs are dead.
- **2 models enabled**: `qwen3-coder-30b-a3b` (preset
  `qwen/qwen3-coder-30b-a3b-instruct-fp8`, new this session) + `bge-m3`. `qwen3-6-27b`
  entry kept in `stack.yaml` but `enabled: false`, for reference/rollback only.
- **Qwen3-Coder-30B-A3B-Instruct-FP8**: MoE, ~30.5B total / ~3.3B active params per
  token, official pre-quantized FP8 checkpoint (`Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8`,
  fine-grained per-block scales, same quant style as the old `qwen3-6-27b`). First-guess
  tuning (`gpu_memory_utilization: 0.85, max_model_len: 32768, max_num_seqs: 128`) worked
  on the **first attempt** — no measure-and-adjust loop needed, unlike gotcha #13's dense
  3-model exercise. No Mamba-cache-block ceiling either (standard MoE transformer, not
  Qwen3.6's hybrid Mamba/attention design). Combined GPU usage with `bge-m3`: **39.0/46.1
  GiB** (~7GB margin).
- **Decode throughput measured at ~94 tokens/s** (389 completion tokens in 4.14s wall
  time, `qwen3-6-27b` for comparison measured ~16-17 tok/s under gotcha #21) — **~5.5x
  faster**, confirms the MoE active-vs-total-params hypothesis and resolves the
  "grays out" UX complaint in practice, without needing either of gotcha #21's two
  unapplied fix options (FP8 kernel tuning / disabling default thinking). Also confirmed
  non-thinking by default (`reasoning_parser: null` correct, per the "-Instruct" naming
  pattern from gotcha #17's qwen3-4b-instruct note) — a plain chat completion came back
  with clean `content`, no leaked `<think>` block, using only 2 completion tokens for
  "Say OK and nothing else."
- **Tool calling confirmed working on `tool_call_parser: qwen3_coder`** — live-tested
  with a real `tools`-bearing request: `finish_reason: "tool_calls"`, `tool_calls` array
  correctly populated, only 22 completion tokens (vs `qwen3-6-27b`'s ~2000-token
  reasoning overhead before it could call a tool, gotcha #17) — this model reasons far
  less verbosely, if at all, before acting.
- All containers healthy: `vllm-qwen3-coder-30b-a3b`, `vllm-bge-m3`, `litellm`, `nginx`,
  `open-webui`, `grafana`, `postgres`, `redis`, `prometheus`, exporters.
- Verified end-to-end: `https://32.193.88.243/healthz` → `ok`; chat completion against
  `qwen3-coder-30b-a3b` (the `stack.yaml` id — not the dotted `served_model_name`, see
  gotcha #8/#12) returned a valid response through the gateway.
- TLS cert regenerated this session with SAN `DNS:llm.internal.example.com,
  IP:32.193.88.243`; local trust copy at `E:\LLMStack\llm-stack-cert.pem` refreshed to
  match.
- **Billing actively accruing** — ~$1.86/hr on-demand, ~$1,340/mo if left running 24/7.
  Tear down with `deploy/aws/teardown.sh --yes` when done testing.
- `gateway.litellm.default_model` is `qwen3-coder-30b-a3b` — `opencode.json` at
  `E:\hw\opencode.json` still points at a long-dead IP (`18.235.60.53`) and will need
  updating to `32.193.88.243` before opencode will work against this deployment.
- **New preset `configs/models/qwen/qwen3-coder-30b-a3b-instruct-fp8.yaml` and
  `stack.yaml` changes are local-only, not yet committed to git** — ask if you want them
  committed (matches the standing "don't commit without being asked" rule). A separate
  bf16 preset `qwen/qwen3-coder-30b-a3b-instruct` already existed in the repo (needs an
  80GB GPU, not used here) — the new FP8 variant is what's actually deployed.
- The `awsqwen27` branch's earlier commit (`6e5363b`, the `qwen3-6-27b`/vLLM v0.25.1
  work) is still local-only too — `origin/awsqwen27` on GitHub is one commit behind.
  Deploying this session worked around that by `scp`-ing the needed files (`.env`,
  `stack.yaml`, `versions.env`, `scripts/render.py`, the preset files) directly onto the
  instance rather than pushing — `deploy/aws/provision.sh`'s remote `git clone` only
  pulls whatever's actually on `main` on GitHub (just the initial commit), so any future
  redeploy needs the same manual file-copy step (or a push) to get a working config.

## AWS access

- **AWS CLI profile**: `brijesh` — always `export AWS_PROFILE=brijesh` before AWS calls.
  On git-bash/Windows, also `export MSYS_NO_PATHCONV=1` for calls with leading-slash args.
- **SSH**: `ssh -i deploy/aws/.state/llm-stack-key.pem ubuntu@32.193.88.243`
- **Teardown**: `deploy/aws/teardown.sh` — verified correct (tag-based discovery of
  instance/SG/EIP, both EBS volumes have `DeleteOnTermination=true`). Use it once done
  with any redeploy to stop charges.

## Previous live deployments (torn down, kept for reference)

- **`g6e.xlarge`** (1x L40S 48GB), region `us-east-1`, instance `i-0ac190b2d8c0fbffc`,
  IP `13.217.184.112` — ran `qwen3-6-27b` (dense) + `bge-m3`, torn down 2026-07-25 after
  validation, superseded by the current `i-0f3e32ad0b6b4f26d`/`32.193.88.243` deployment
  above (swapped to the MoE `qwen3-coder-30b-a3b` for the throughput fix).
- **`g4dn.xlarge`** (1x T4 16GB), region `us-east-1`, IP `18.235.60.53` — the original
  T4 deployment, torn down earlier still.

## URLs

Live now at Elastic IP `32.193.88.243`:

| Service | URL | Notes |
|---|---|---|
| Open WebUI | `https://32.193.88.243/` | main chat UI |
| LiteLLM admin UI | `https://32.193.88.243:8443/ui/` | **dedicated port** — do not try `/ui` on 443, see gotcha below |
| Grafana | `https://32.193.88.243/grafana/` | login: `GRAFANA_ADMIN_USER`/`GRAFANA_ADMIN_PASSWORD` in `.env` |
| API gateway (OpenAI-compatible) | `https://32.193.88.243/v1/` | LiteLLM proxy |
| Health check | `https://32.193.88.243/healthz` | |

TLS is self-signed (`stack.yaml: stack.tls.mode: self-signed`), SAN covers both
`llm.internal.example.com` and `32.193.88.243`. Local trust copy (e.g. for
`NODE_EXTRA_CA_CERTS`) lives at `E:\LLMStack\llm-stack-cert.pem`, refreshed for this IP.

Credentials (master key, Grafana admin password, DB passwords, virtual LiteLLM keys)
live in `.env` — never duplicated here. `WEBUI_LITELLM_KEY` in `.env` is the key Open
WebUI itself uses against LiteLLM (see gotcha #4 for how it must be created).

## opencode integration

`E:\hw\opencode.json` is configured with a custom `@ai-sdk/openai-compatible` provider
— **still points at the old, long-dead IP `18.235.60.53`**; needs updating to
`32.193.88.243` to work against the current deployment (not yet done — out-of-repo
file, hasn't been requested). Uses a dedicated LiteLLM
virtual key (`key_alias: opencode-cli`). Declares an explicit `"limit": {"context":
16384, "output": 4096}` on the `qwen3-4b` model — opencode can't autodetect context
limits for custom providers, so without this it defaults to requesting far more output
than the model supports and immediately overflows. `NODE_EXTRA_CA_CERTS` must point at
`llm-stack-cert.pem` for the self-signed cert to be trusted (`$env:NODE_EXTRA_CA_CERTS`
in PowerShell).

## Known gotchas (found and fixed across sessions)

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
   `data['ui']['enable_signup']` in the `config` table directly rather than fighting the
   env var. This is also why signup re-locks itself once a *real* signup succeeds —
   that's expected, matching `stack.yaml`'s intended `signup: false` steady state.

3. **`edge_rate_limit_rps` default (10, burst 30) is too low for SPA page loads.**
   Open WebUI's initial page load fires 50+ parallel JS chunk requests; hitting the
   burst limit causes scattered 429s on chunk fetches, which the SvelteKit app surfaces
   as a generic **"500: Internal Error"** toast — no actual 500 appears in any service's
   logs, which is the tell. Bumped to `50` (burst 150) in `stack.yaml`. If this error
   recurs, check nginx access logs for 429s on `/_app/immutable/...` before assuming
   it's a backend bug.

4. **LiteLLM virtual keys: `--budget 0` means a hard $0 spending cap**, not
   "unlimited" — every request, including listing models, gets rejected with
   `BudgetExceededError`. `docs/QUICKSTART.md`'s own instruction (`--budget 0` =
   "unlimited") is **wrong**; `scripts/keys.sh` passes it straight through as
   `max_budget: float(budget)`, so `0` really does mean `max_budget: 0.0`. There is no
   CLI flag to pass a true `null`/unlimited budget through `./llmstack keys create` as
   currently written — to get one, call LiteLLM's `/key/generate` directly from inside
   the `litellm` container (via `compose exec -T litellm python3 -c "..."`) with the
   `max_budget` key omitted from the JSON payload entirely. This bit
   `WEBUI_LITELLM_KEY` twice now (T4 deploy and the `g6e.xlarge` redeploy) — both times
   surfaced as Open WebUI's model dropdown being empty / a 401 "Malformed API Key" (the
   second time because `.env` had `WEBUI_LITELLM_KEY=` blank on a fresh redeploy, not
   even attempted via the buggy `--budget 0` path).

5. **`./llmstack restart <service>` does not pick up new compose/env config** — it's
   equivalent to `docker restart`, not a recreate. Same is true of plain `docker start`
   on an already-created container: it reuses the OLD command/config baked in at
   creation time. To apply `stack.yaml`/`.env`/compose changes to a single service
   (without pulling in unrelated profile-gated deps):
   ```
   source scripts/lib.sh
   compose $(active_profiles) up -d --force-recreate --no-deps <service...>
   ```
   `active_profiles()` must be sourced inside the *same* shell invocation as the
   `compose` call — over SSH that means one `bash -c "source scripts/lib.sh && compose ..."`,
   not sourcing it in an outer shell first.

6. **qwen3-4b's context window is capped by whatever VRAM it actually has available,
   not by the model.** On the old T4 box (16GB, shared with `bge-m3`, `float16` only —
   T4 has no bf16), the KV-cache pool topped out around **16816 tokens**, so the
   preset's default `max_model_len: 32768` crashed the engine outright at startup
   (clean failure, not silent OOM); settled on `max_model_len: 16384` there. On the new
   `g6e.xlarge`/L40S (48GB, 3-way shared — see gotcha #13), it's now `max_model_len:
   8192`, driven by GPU-memory budget rather than the T4's lack-of-bf16 constraint.
   `gpu_memory_utilization` fixes the KV-cache pool size *independent* of
   `max_model_len` — raising `max_model_len` up to the pool's ceiling costs almost no
   extra VRAM, it only raises the ceiling for a single sequence's length.

7. Docker Compose `profiles:` — targeting a single service on `compose up` does not
   pull in its profile-gated dependencies unless the profile is also passed; use
   `active_profiles()` from `scripts/lib.sh` rather than guessing `--profile` flags.

8. `models[].id` in `stack.yaml` must be lowercase alphanumeric/dash only — no dots —
   because it becomes a container/service name. This bit `Qwen3.6-27B`: the model id
   is `qwen3-6-27b` while `served_model_name` (what API clients request **directly
   against vLLM**) is `qwen3.6-27b`, set explicitly in the preset. `./llmstack validate`
   catches this with a clear error if you forget. **Important**: LiteLLM's own model
   list (`/v1/models` through the gateway, and what `model=` must be set to in
   chat-completion requests routed through LiteLLM) uses the `stack.yaml` **id**
   (`qwen3-6-27b`), not the dotted `served_model_name` — the two names diverge and only
   the id works when talking to the gateway, confirmed live via `curl
   /v1/chat/completions` (dotted name → `400 Invalid model name`, id → success).

9. Colocating multiple vLLM containers on the same physical GPU (`gpus: [0]` on more
   than one model) requires manually keeping their `gpu_memory_utilization` fractions
   summing to < 1.0 — each is an independent process with no awareness of the others'
   allocation. `./llmstack render` emits a warning (not an error) whenever it detects
   more than one enabled model sharing a GPU, as a nudge to check the math; it doesn't
   validate the sum itself. See gotcha #13 for why "summing to < 1.0" alone is nowhere
   near sufficient.

10. **Qwen3.6-27B-FP8 needs vLLM ≥ v0.25.1.** Its internal architecture name is
    `qwen3_5` (`Qwen3_5ForConditionalGeneration`); older vLLM/transformers (the stack
    shipped pinned to `v0.8.5`) doesn't recognize it and fails immediately at engine
    startup: `ValueError: The checkpoint you are trying to load has model type
    'qwen3_5' but Transformers does not recognize this architecture.` Fixed by bumping
    `VLLM_IMAGE` in `versions.env` to `vllm/vllm-openai:v0.25.1`.

11. **vLLM v0.25.1 removed the `--task embedding` CLI flag** (used by the `bge-m3`
    preset) — replaced by `--runner pooling`. Old flag fails hard:
    `vllm: error: unrecognized arguments: --task embedding`. Fixed in
    `scripts/render.py`'s `_vllm_command()`: `if merged.get("task") == "embedding": args
    += ["--runner", "pooling"]`.

12. See gotcha #8 — LiteLLM routing uses the `stack.yaml` id, not `served_model_name`.

13. **Colocating 3 vLLM processes on one 48GB L40S is a real empirical tuning exercise,
    not just "make the fractions sum to < 1.0."** Found in order, each one blocking the
    next:
    - vLLM v0.21+'s CUDA-graph memory profiling (on by default) makes a nominal
      `gpu_memory_utilization` **smaller** than stated — e.g. vLLM logs "the current
      --gpu-memory-utilization=0.7000 is equivalent to ~0.6842 without CUDA graph
      memory profiling." Budget for this shrinkage, don't take the nominal number at
      face value.
    - Qwen3.6's **hybrid Mamba/attention architecture** imposes a *second*, independent
      ceiling on `max_num_seqs`: one "Mamba cache block" per concurrent decode
      sequence, sized by whatever KV-cache memory ends up available. Preset defaults
      (128, then 256 for qwen3-4b) blew past the actual available blocks and failed
      during CUDA graph capture: `ValueError: max_num_seqs (128) exceeds available
      Mamba cache blocks (33)... lower max_num_seqs to at most 33 or increase
      gpu_memory_utilization.` Not something ordinary KV-cache-size math predicts.
    - `gpu_memory_utilization` is a fraction of **total device memory**, not of
      whatever is *currently free* — it has nothing to do with other processes' real
      usage. Set it below what a model's own weights need and it fails right after
      loading weights (`No available memory for the cache blocks`); set it above what's
      *actually* free (because sibling processes are already using real GPU memory) and
      it fails at startup with an explicit, precise diagnostic: `ValueError: Free
      memory on device cuda:0 (10.58/44.39 GiB) on startup is less than desired GPU
      memory utilization (0.24, 10.65 GiB).` — useful because it tells you exactly how
      much headroom you're missing.
    - **Final working values**, all three containers stably `healthy`/`restarts=0`,
      combined GPU usage ~44.4/46.1 GiB:
      ```yaml
      qwen3-6-27b: { gpu_memory_utilization: 0.74, max_model_len: 16384, max_num_seqs: 32 }
      qwen3-4b:    { gpu_memory_utilization: 0.22, max_model_len: 8192,  max_num_seqs: 64 }
      bge-m3:      { gpu_memory_utilization: 0.06 }
      ```
      These are tuned to *this specific trio* on *this specific GPU* — changing any one
      model's settings (or swapping a model) means redoing this measure-and-adjust loop,
      not just eyeballing fractions.

14. **Grafana's bind-mounted data dir needs to be owned by UID/GID 472** (Grafana's
    container-internal user) on the host, or the container crash-loops immediately:
    `GF_PATHS_DATA='/var/lib/grafana' is not writable` /
    `mkdir: can't create directory '/var/lib/grafana/plugins': Permission denied`. Hit
    this on a fresh `g6e.xlarge` provision because `data/grafana/` on a new EBS volume
    is created `root:root` by default. Fix: `sudo chown -R 472:472
    data/grafana`, then `--force-recreate` (gotcha #5) the `grafana` service — plain
    `docker start` will keep failing since the ownership issue is on the host bind
    mount, not something a restart alone fixes, but the container itself doesn't cache
    stale config here, the fix is purely the chown.

15. Provisioning a fresh instance is dominated by weight download time, not boot time:
    budget ~20–35 min end-to-end for a `qwen3.6-27b`-class deploy (~37GB combined FP8 +
    bf16 + embedding weights from Hugging Face), not the EC2 instance boot itself.

16. **`deploy/aws/provision.sh` only opens ports 22, 80, 443 in the security group** —
    it does NOT open 8443, even though the LiteLLM admin UI is only reachable on that
    port (gotcha #1). nginx serves it correctly on the box (`curl localhost:8443/ui/`
    returns 200) but the request never arrives from outside — the tell is a browser
    "can't reach this page" / connection timeout, not an HTTP error, since the SG drops
    the packets before they hit nginx. Fix: `aws ec2 authorize-security-group-ingress
    --group-id <sg> --ip-permissions
    IpProtocol=tcp,FromPort=8443,ToPort=8443,IpRanges=[{CidrIp=0.0.0.0/0}]` (profile
    `brijesh`). Not yet folded back into `provision.sh` itself — every fresh deploy
    will hit this until it is.

17. **Qwen3.6's tool calling was silently broken by the wrong `tool_call_parser`, and
    its reasoning output leaked unparsed by the wrong `reasoning_parser`.** Both were
    root-caused via live API testing, not guesswork:
    - `tool_call_parser: hermes` (the preset's original default) does not match
      Qwen3.6's actual tool-call output format
      (`<tool_call><function=name><parameter=x>value</parameter></function></tool_call>`).
      A real `tools`-bearing request came back with `tool_calls: null` and the raw XML
      dumped into `content` instead. vLLM v0.25.1 ships a dedicated `qwen3_xml` parser
      that matches this format exactly (confirmed present in `--tool-call-parser`'s
      `--help` enum). Fixed by setting `tool_call_parser: qwen3_xml`.
    - `reasoning_parser: null` (the preset's original default, on the wrong assumption
      that thinking mode was off by default) let raw `<think>...</think>` blocks leak
      unparsed into `content`. Qwen3.6 emits `<think>` by default. vLLM v0.25.1 has a
      dedicated `qwen3` reasoning parser (confirmed via
      `ReasoningParserManager.get_reasoning_parser("qwen3")`). Fixed by setting
      `reasoning_parser: qwen3`.
    - Qwen3.6 reasons **verbosely** before emitting a tool call — `max_tokens: 200` and
      `max_tokens: 500` both truncated mid-`<think>` (`finish_reason: "length"`,
      `tool_calls: null`) even with both parser fixes correctly applied.
      `max_tokens: 2000` succeeded (`finish_reason: "tool_calls"`, correctly populated
      `tool_calls` array, `reasoning_content` cleanly separated) — that run only used
      149 completion tokens, but reasoning length varies run-to-run, so budget
      generously in any agent-mode client (VS Code `chatLanguageModels.json`'s
      `maxOutputTokens` included).
    - Both preset files (`configs/models/qwen/qwen3.6-27b.yaml` and
      `.../qwen3-4b-instruct.yaml`) got the `tool_call_parser` fix; only qwen3.6-27b's
      `reasoning_parser` fix was live-tested (qwen3-4b was removed from the deployment
      — see "Current status" — before its container could be verified with the fix
      applied; Qwen3-4B-Instruct-2507 is documented as the non-thinking variant, so
      `reasoning_parser: null` is likely still correct for it, but unconfirmed).

18. **LiteLLM's response cache (`gateway.litellm.cache: true`) silently serves stale
    completions for identical request payloads even after the backend model config
    changes.** Retesting the tool-call parser fix returned a byte-identical response
    (same `id`, same `created` timestamp) to a much older pre-fix test, because the
    request body hashed identically. Bypass when testing after a config change by
    adding `"cache": {"no-cache": true}` to the request body.

19. **nginx caches the resolved upstream container IP** — after `--force-recreate`-ing
    any service nginx proxies to (e.g. `litellm`), the new container gets a new
    internal Docker IP but nginx keeps talking to the old one, giving `502 Bad Gateway`
    even though the new container itself reports `healthy`. Fix: `compose exec nginx
    nginx -s reload` after recreating any proxied service.

20. **Force-recreating multiple GPU-colocated vLLM containers in the same `compose ...
    up -d --force-recreate --no-deps svcA svcB` call races for GPU memory and can
    break the larger model's startup**, even with unchanged, previously-working
    `gpu_memory_utilization` values. A smaller/faster-starting container can claim its
    memory slice before the larger one gets a chance, so the larger one then fails
    with `Free memory on device cuda:0 (X/Y GiB) on startup is less than desired GPU
    memory utilization`. Fix: recreate colocated GPU-sharing containers **one at a
    time, largest/most memory-hungry first**, waiting for each to reach `healthy`
    before starting the next (`docker start` is fine for ones whose config didn't
    change).

21. **Open WebUI chat feels like it "grays out" for a long time before anything
    appears — root cause is the model, not nginx/Open WebUI.** Diagnosed by testing
    the raw gateway directly (bypassing Open WebUI entirely) with `curl -N` streaming
    and `time_starttransfer`:
    - **Single-request decode throughput is only ~16-17 tokens/s** (confirmed straight
      from vLLM's own periodic throughput log line: `Avg generation throughput: 16.7
      tokens/s, Running: 1 reqs`) — slow for a 27B FP8 model on a dedicated L40S. Very
      likely explained by a startup warning that had been scrolling by unnoticed:
      `Using default W8A8 Block FP8 kernel config. Performance might be sub-optimal!
      Config file not found at .../N=16384,K=5120,device_name=NVIDIA_L40S,dtype=fp8_w8a8,
      block_shape=[128,128].json` — vLLM ships pre-tuned FP8 GEMM kernel configs for
      common GPU/shape pairs but has none for this exact L40S + Qwen3.6 shape, so every
      token (reasoning AND content) pays an untuned-kernel tax.
    - **Qwen3.6 thinks by default, invisibly, and the length is highly variable.** Same
      exact prompt run twice: once 0 reasoning tokens, once **586 completion tokens
      total for only 446 characters of visible answer** — the rest was an unseen
      `<think>` block. At ~17 tok/s that's ~25-30s of nothing rendering before the
      visible answer starts, which is what reads as the UI "graying out."
    - **Ruled out**: nginx buffering (`proxy_buffering off` confirmed set on both the
      `/v1/` gateway path and the Open WebUI path in `generated/nginx.conf`) and an
      extra network hop (Open WebUI's backend talks to `litellm:4000` directly over the
      internal Docker network for chat traffic — bypasses nginx/TLS for that leg
      entirely). Raw `time_starttransfer` in testing was 16ms — the gateway itself
      starts streaming immediately; the wait is 100% generation time.
    - **Effectively resolved 2026-07-26** by swapping the deployed model to
      `qwen3-coder-30b-a3b` (MoE) instead of applying either identified fix — see
      "Current status." ~94 tok/s measured vs ~16-17 tok/s, and the new model doesn't
      think by default, so both root causes here (untuned FP8 kernel tax, invisible
      default reasoning) are sidestepped rather than fixed. **Caveat**: neither
      underlying cause was actually fixed — if a *dense* model is ever redeployed here
      again, expect this exact symptom to resurface and need one of the two original
      fix options.

22. **`g6e.xlarge` isn't supported in every AZ within a region — the default subnet
    `provision.sh` picks can land you in an unsupported one.** `RunInstances` failed
    outright: `"Your requested instance type (g6e.xlarge) is not supported in your
    requested Availability Zone (us-east-1f). Please retry ... choosing us-east-1a,
    us-east-1b, us-east-1c, us-east-1d."` The default subnet for the account/region
    happened to be in `us-east-1f`. Fixed by looking up the default subnet for a
    supported AZ (`aws ec2 describe-subnets --filters Name=default-for-az,Values=true`)
    and passing it explicitly: `AWS_SUBNET_ID=subnet-042ae4293b6a67abe
    ./deploy/aws/provision.sh` (that subnet is `us-east-1a`). Worth checking before every
    fresh provision of a `g6e.*` instance type, not just once.

23. **The Deep Learning Base OSS Nvidia Driver AMI's 75GB root disk is mostly consumed
    before you even pull a model image.** `/usr` alone (driver/CUDA/toolkit install)
    measured ~47GB. Docker on this AMI uses the **containerd snapshotter image store**
    (`docker info | grep driver-type` → `io.containerd.snapshotter.v1`), meaning image
    layers land under `/var/lib/containerd`, not the classic `/var/lib/docker/overlay2`
    — relocating just `/var/lib/docker` via `daemon.json`'s `data-root` is **not
    enough**. Pulling the vLLM v0.25.1 image (15-20GB+) failed mid-extract: `failed to
    extract layer ... write ... no space left on device`. Root-caused via `df -h /`
    (only 24GB free), `du -sh /var/lib/docker` (220KB — nearly empty) vs `du -sh
    /var/lib/containerd` (6.3GB and climbing). Fixed by stopping `docker`+`containerd`,
    deleting both now-disposable dirs, symlinking both to subdirectories of the large
    (150GB) data EBS volume that's already mounted at the repo's `data/` dir
    (`/opt/llm-stack/llm-stack/data/containerd` and `.../data/docker`), then restarting
    both services — confirmed via `docker info | grep "Docker Root Dir"`. Do this
    **before** the first `./llmstack up` on any fresh instance using this AMI, not after
    hitting the error.

24. **Prometheus needs its bind-mounted data dir owned by UID/GID 65534 (`nobody`)** on
    a fresh EBS volume, same class of bug as Grafana's gotcha #14 but a different
    service/UID. Symptom: `docker logs llm-stack-prometheus` → `panic: Unable to create
    mmap-ed active query log` / `open /prometheus/queries.active: permission denied`.
    Confirmed the required UID via `docker inspect -f "{{.Config.User}}"` → `nobody`
    (65534). Fix: `sudo chown -R 65534:65534 data/prometheus`, then `--force-recreate
    --no-deps prometheus` (gotcha #5). Expect **both** this and gotcha #14's Grafana
    chown to be needed on every fresh EBS volume/instance, not just the first time this
    was found.

25. **`./llmstack up` can abort on a dependency that's merely slow to pass its health
    check, not actually broken** — `dependency failed to start: container X is
    unhealthy`. Distinguish a false alarm from a real failure by checking the flagged
    container directly (`docker inspect` / `docker ps`, using the real
    `llm-stack`-prefixed container name — see below) before assuming it needs a fix; if
    it's already `healthy` or trending that way, just re-run `./llmstack up`. This is
    distinct from gotcha #20's GPU-memory race — no config or GPU issue involved, purely
    a startup-ordering/timing artifact. Relatedly: **this repo's containers are all
    prefixed `llm-stack-`** (e.g. `llm-stack-vllm-qwen3-coder-30b-a3b`, not bare
    `vllm-qwen3-coder-30b-a3b`) — a bare-name `docker inspect` silently fails if stderr
    is suppressed, which can produce a persistently misleading "not found"/fallback
    status in any ad-hoc monitoring script.

## Not yet done / open items

- **Instance is live and billing** (`i-0f3e32ad0b6b4f26d` / `32.193.88.243`, ~$1.86/hr) —
  tear down via `deploy/aws/teardown.sh --yes` when done testing to stop charges.
- **This session's changes are local-only, uncommitted**: new preset
  `configs/models/qwen/qwen3-coder-30b-a3b-instruct-fp8.yaml` and the `stack.yaml`
  model-swap edits. Ask before committing/pushing — not yet requested. Separately, the
  earlier `6e5363b` commit (qwen3-6-27b/vLLM v0.25.1 work, from the prior session) is
  also still unpushed — `origin/awsqwen27` on GitHub is one commit behind local `main`
  branch state. No PR is open.
- `E:\hw\opencode.json` still needs its IP updated to `32.193.88.243` (currently
  `18.235.60.53`, long dead) — out-of-repo file, not touched automatically.
- Rate-limiter non-enforcement finding from an earlier investigation (nginx) —
  documented, non-blocking, not revisited since.
- Consider folding the now-fixed issues (gotchas #4, #10, #11, #13, #14, #17, #22, #23,
  #24) back into `deploy/aws/user-data.sh` / `provision.sh` / `docs/QUICKSTART.md` so a
  fresh deploy doesn't have to rediscover them by hand again — the `--budget 0` docs bug
  (#4), the AZ/subnet gap (#22), and the containerd-storage-location trap (#23) in
  particular cost real time this session and would hit anyone following the repo as
  shipped.
- Gotcha #21 (slow single-request throughput + default invisible reasoning) is
  effectively resolved in practice by this session's model swap to
  `qwen3-coder-30b-a3b`, but the two underlying root causes (untuned FP8 GEMM kernel for
  this exact L40S shape, default-on thinking mode) were never actually fixed — would
  resurface if a dense model is redeployed here again.
- The `qwen3-coder-30b-a3b` tuning values (`gpu_memory_utilization: 0.85,
  max_model_len: 32768, max_num_seqs: 128`) worked first-try for this exact 2-model
  (`qwen3-coder-30b-a3b` + `bge-m3`) pairing on a 48GB L40S — re-verify (gotcha #13's
  measure-and-adjust process) on next redeploy rather than assuming they still hold if
  the model mix changes. The old `qwen3-6-27b` tuned values are preserved in its now-
  `enabled: false` `stack.yaml` entry for reference/rollback.
