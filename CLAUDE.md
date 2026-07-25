# llm-stack — operational notes

Self-hosted LLM stack (vLLM + LiteLLM gateway + Open WebUI + Grafana).

## Current status (as of 2026-07-25)

**TORN DOWN.** The `awsqwen27` branch was deployed and fully validated (see below) on
a `g6e.xlarge` instance (1x L40S 48GB), region `us-east-1`, profile `brijesh`, then
torn down via `deploy/aws/teardown.sh` once testing was complete, to stop billing.
Instance ran `2026-07-25T11:16:51Z` → torn down `2026-07-25T14:4x:xxZ` (~3.4-3.5 hrs),
approx. cost **~$6.35** at the ~$1.86/hr on-demand rate (see teardown output for the
exact stop time). The config below reflects the final, live-validated state at the
time of teardown — redeploying (`deploy/aws/provision.sh`) will need a new instance ID
/ Elastic IP, everything else here still applies as the known-good starting point:

- **Instance**: `i-0ac190b2d8c0fbffc`, Elastic IP `13.217.184.112` (stable — won't
  change unless the EIP is released).
- **Only 2 models enabled now**: `qwen3-6-27b` + `bge-m3`. `qwen3-4b` was explicitly
  removed at the user's request ("I dont want model qwen3-4b.") — disabled in
  `stack.yaml` (`enabled: false`), container stopped/removed, litellm + nginx reloaded.
  Combined GPU usage dropped from ~44.4/46.1 GiB (3 models) to ~34.2/46.1 GiB (2
  models), then **retuned to use the freed headroom**: `qwen3-6-27b` bumped
  `gpu_memory_utilization` `0.74`→`0.88` and `max_model_len` `16384`→`32768` (preset
  default, restored), `max_num_seqs` `32`→`64` — live-tested healthy, restarts=0,
  Mamba cache block ceiling (gotcha #13) NOT exceeded at 64. New combined GPU usage
  **~40.7/46.1 GiB** (~4.6GB margin left). vLLM-reported numbers post-retune: GPU KV
  cache size 115,370 tokens (was 26,093), available KV cache memory 8.12 GiB (was 2.06
  GiB), maximum concurrency at full 32,768-token requests 3.52x (was 1.59x at
  16,384-token requests) — all roughly 3.5-4.4x better than before the retune.
- All containers healthy: `vllm-qwen3-6-27b`, `vllm-bge-m3`, `litellm`, `nginx`,
  `open-webui`, `grafana`, `postgres`, `redis`, `prometheus`, exporters.
- Verified end-to-end: `https://13.217.184.112/healthz` → `ok`; a real chat completion
  against `qwen3-6-27b` (LiteLLM model id — **not** the dotted `qwen3.6-27b`
  `served_model_name`, see gotcha #12) through the gateway returned a valid response.
- **Tool calling / VS Code Agent Mode confirmed working end-to-end** (see gotcha #17):
  fixed `tool_call_parser: hermes` → `qwen3_xml` and `reasoning_parser: null` →
  `qwen3`. Live-tested with a real `tools`-bearing request: `finish_reason:
  "tool_calls"`, `tool_calls` array correctly populated, `reasoning_content` cleanly
  separated from `content`. The model reasons verbosely before calling a tool (up to
  ~500 tokens of `<think>` was NOT enough in testing; 2000 was) — set a generous
  `maxOutputTokens` in any agent-mode client config.
- TLS cert regenerated with SAN `DNS:llm.internal.example.com, IP:13.217.184.112`;
  local trust copy at `E:\LLMStack\llm-stack-cert.pem` is now stale (IP will change on
  next deploy — regenerate per the TLS steps used this session).
- **Not billing anymore** — torn down via `deploy/aws/teardown.sh`. ~$1.86/hr on-demand
  rate, ~$1,340/mo if left running 24/7, for reference on any future redeploy.
- `gateway.litellm.default_model` is `qwen3-6-27b` (changed from `qwen3-4b` after that
  model was removed) — `opencode.json` at `E:\hw\opencode.json` still points at the old
  torn-down IP `18.235.60.53` and will need updating to whatever new Elastic IP the next
  deploy gets before opencode will work again.
- **Config committed to git** on `awsqwen27` (this session) — no longer an uncommitted
  diff. What was committed:
  - `versions.env`: `VLLM_IMAGE` bumped `v0.8.5` → `v0.25.1` (required — see gotcha #10).
  - `scripts/render.py`: `--task embedding` → `--runner pooling` (see gotcha #11).
  - `stack.yaml`: final tuned `gpu_memory_utilization`/`max_model_len`/`max_num_seqs`
    values (see gotcha #13 and #21), `qwen3-4b` disabled, `default_model` →
    `qwen3-6-27b`.
  - `configs/models/qwen/qwen3.6-27b.yaml`: `tool_call_parser` → `qwen3_xml`,
    `reasoning_parser` → `qwen3` (live-tested, see gotcha #17).
  - `configs/models/qwen/qwen3-4b-instruct.yaml`: same parser fix applied, but never
    live-tested since the model was disabled before a healthy container came back up —
    this file is now inert (model disabled) but still committed as-is.
  - Not yet pushed to the remote, and no PR opened — ask if you want either done.
- A GitHub PR is not open yet — link was offered (`.../pull/new/awsqwen27`) but the
  user hasn't asked for it to be created.

## AWS access

- **AWS CLI profile**: `brijesh` — always `export AWS_PROFILE=brijesh` before AWS calls.
  On git-bash/Windows, also `export MSYS_NO_PATHCONV=1` for calls with leading-slash args.
- **SSH**: `ssh -i deploy/aws/.state/llm-stack-key.pem ubuntu@13.217.184.112`
- **Teardown**: `deploy/aws/teardown.sh` — verified correct (tag-based discovery of
  instance/SG/EIP, both EBS volumes have `DeleteOnTermination=true`). Use it once done
  with any redeploy to stop charges.

## Previous live deployment (torn down, kept for reference)

- **Instance**: `g4dn.xlarge` (1x T4 16GB), region `us-east-1`, IP `18.235.60.53`
  (torn down; superseded by the `g6e.xlarge`/`13.217.184.112` deployment above).

## URLs

Live now at Elastic IP `13.217.184.112`:

| Service | URL | Notes |
|---|---|---|
| Open WebUI | `https://13.217.184.112/` | main chat UI |
| LiteLLM admin UI | `https://13.217.184.112:8443/ui/` | **dedicated port** — do not try `/ui` on 443, see gotcha below |
| Grafana | `https://13.217.184.112/grafana/` | login: `GRAFANA_ADMIN_USER`/`GRAFANA_ADMIN_PASSWORD` in `.env` |
| API gateway (OpenAI-compatible) | `https://13.217.184.112/v1/` | LiteLLM proxy |
| Health check | `https://13.217.184.112/healthz` | |

TLS is self-signed (`stack.yaml: stack.tls.mode: self-signed`), SAN covers both
`llm.internal.example.com` and `13.217.184.112`. Local trust copy (e.g. for
`NODE_EXTRA_CA_CERTS`) lives at `E:\LLMStack\llm-stack-cert.pem`, refreshed for this IP.

Credentials (master key, Grafana admin password, DB passwords, virtual LiteLLM keys)
live in `.env` — never duplicated here. `WEBUI_LITELLM_KEY` in `.env` is the key Open
WebUI itself uses against LiteLLM (see gotcha #4 for how it must be created).

## opencode integration

`E:\hw\opencode.json` is configured with a custom `@ai-sdk/openai-compatible` provider
— **still points at the old, torn-down IP `18.235.60.53`**; needs updating to
`13.217.184.112` to work against the current deployment. Uses a dedicated LiteLLM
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
    - Not fixed as of this session — options identified but not applied: (a) disable
      default thinking mode for plain chat via a chat-template flag (Qwen3 supports
      this) at some cost to answer quality / tool-calling reliability (thinking helped
      tool-call accuracy per gotcha #17), or (b) source/generate a tuned FP8 kernel
      config for this specific L40S shape via vLLM's kernel-tuning tooling.

## Not yet done / open items

- Instance is torn down — no active billing. Redeploying means `deploy/aws/provision.sh`
  gets a new instance ID / Elastic IP; update `E:\hw\opencode.json` and the TLS cert SAN
  to whatever the new IP is (both currently reference the now-terminated
  `13.217.184.112`, which itself superseded an earlier torn-down `18.235.60.53`).
- Config is committed on `awsqwen27` but **not pushed**, and no PR is open (link was
  offered earlier, not yet requested) — ask if either is wanted.
- Rate-limiter non-enforcement finding from an earlier investigation (nginx) —
  documented, non-blocking, not revisited since.
- Consider folding the now-fixed issues (gotchas #4, #10, #11, #13, #14, #17) back into
  `deploy/aws/user-data.sh` / `provision.sh` / `docs/QUICKSTART.md` / the
  `qwen/qwen3.6-27b` preset's committed defaults so a fresh deploy doesn't have to
  rediscover them by hand again — the `--budget 0` docs bug (#4) and the
  hermes/qwen3_xml tool-parser bug (#17) in particular are footguns for anyone
  following the repo as shipped.
- Gotcha #21 (slow single-request throughput + default invisible reasoning) is
  unresolved — worth tackling before the next redeploy if chat latency matters:
  either a tuned FP8 kernel config for the L40S shape, or disabling default thinking
  for plain chat.
- The final tuned `qwen3-6-27b` values (`gpu_memory_utilization: 0.88,
  max_model_len: 32768, max_num_seqs: 64`) are specific to this exact 2-model
  (`qwen3-6-27b` + `bge-m3`) pairing on a 48GB L40S — re-verify on next redeploy rather
  than assuming they still hold if the model mix changes.
