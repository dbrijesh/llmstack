# llm-stack — operational notes

Self-hosted LLM stack (vLLM + LiteLLM gateway + Open WebUI + Grafana).

## Current status (as of 2026-08-07)

**TORN DOWN.** The instance described below (`i-021c544946c6e61a9`, EIP
`52.201.170.214`) was terminated this session at the user's request to stop charges —
confirmed via `aws ec2 terminate-instances` + polling to `terminated` state, EIP
`eipalloc-05bf64b0af314cf6c` released, security group `sg-045b075171a326f36` deleted,
and a follow-up `describe-instances`/`describe-volumes`/`describe-addresses`/
`describe-security-groups` sweep (all filtered on `Name=llm-stack`) confirmed nothing
tagged `llm-stack` remains in `us-east-1` — no ongoing compute/EIP/storage charges.
**The user explicitly chose not to back up the two LoRA adapters trained this session**
(`ft-glassdoor-train`, `ft-train-glassdoor-2`) before teardown — both EBS volumes had
`DeleteOnTermination=true`, so those adapter weights are permanently gone; retraining
from the same datasets (`train.jsonl`/`validation.jsonl`, still present locally) would
be needed to recover them. All code fixes made this session (see below) are safe —
they were edited locally first, then `scp`'d to the instance, so nothing code-side was
lost. **Gotcha found during teardown**: `deploy/aws/teardown.sh` sources `.env`
internally (`set -a; source .env; set +a`), which re-exports the Bedrock IAM user's
static `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` — those shadow `AWS_PROFILE` in the
AWS CLI's credential chain, so simply `export AWS_PROFILE=brijesh`-ing before running
the script silently runs it as the scoped, EC2-unauthorized `llm-stack-bedrock` user
instead (`UnauthorizedOperation: ec2:DescribeInstances`). Worked around this session by
running the script's underlying `aws ec2` calls directly with an explicit
`--profile brijesh` flag (which *does* take precedence over env-var credentials)
rather than via the script — `teardown.sh` itself is not yet fixed for this, so expect
to hit it again next time unless it's patched (e.g. `env -u AWS_ACCESS_KEY_ID -u
AWS_SECRET_ACCESS_KEY` around the script, or move the `.env` sourcing to skip those two
vars specifically).

**Update 2026-08-08: all pending local changes committed and pushed to
`origin/qwen30b`** — commit `400cb2b` ("Add fine-tuning UI, platform console, and
portal; fix SSE status-freeze and eval-chart bugs"), 94 files changed. Included: all
16 tracked-file diffs described throughout this doc, the new `console/`, `finetune/`,
and `gateway/portal/` app directories, and (per explicit user decision) `train.jsonl`/
`validation.jsonl`, the datasets used to verify the fine-tuning pipeline this session.
Excluded (per explicit user decision, left untracked on disk, not deleted): three
stray root-level HTML drafts — `finetune-console.html`, `"llmstack-console (1).html"`,
`platform-portal.html` (superseded by `finetune/app/static_console/index.html` and
`gateway/portal/index.html`). `.gitignore` also gained missing
`console/frontend/{node_modules,dist}/` build-artifact exclusions (mirroring the
existing `finetune/frontend/` entries) before staging, to avoid accidentally
committing a large generated tree. Confirmed pushed via `git log origin/qwen30b..HEAD`
(empty) and `git push` output (`919773c..400cb2b qwen30b -> qwen30b`).

**Before teardown, this session also fixed three real bugs in the fine-tuning UI**
(found while investigating the user's report "steps shows 88/88 and run status is
training and job history says finishing and I don't see the val loss graph points" on
run `train-glassdoor-2`), all now committed and pushed (see update above), and were
live-verified working before the instance came down:
1. **Event-name collision that froze the status display mid-run**:
   `finetune/app/training/train.py` emitted its own subprocess-completion signal as
   event type `"done"` — the same name `finetune/app/job_runner.py` uses for the *real*
   pipeline-terminal event (after deploy). `finetune/app/routers/stream.py`'s SSE loop
   treats any `"done"` as terminal and closes the stream immediately, so the browser
   stopped listening the moment training finished, well before `resuming_inference`/
   `deploying` even started — freezing the run-detail panel on a stale status forever
   while the independently-15s-polled job history list kept updating correctly. Fixed
   by renaming the training script's signal to `"adapter_saved"`.
2. **Frontend status staleness (defense in depth)**: `static_console/index.html`'s SSE
   `'metric'` listener only re-rendered the chart/logs, never synced `S.selected.status`
   (or the deploy-gate panel / cancel-redeploy button state) from incoming `stage`
   events — only at initial fetch or the terminal `'end'`. Fixed to update status (and
   re-render the gate/controls panels) on every `stage`/`error`/`cancelled` event.
3. **Val-loss graph — single-point visibility, not a data bug**: confirmed via the
   `metrics` SQLite table that `eval` events fire correctly (e.g.
   `step 50, eval_loss: 0.1705` on `train-glassdoor-2`, proof the earlier
   `disable_tqdm=True` fix — see gotcha list below — was working). A lone eval
   checkpoint (the norm for a short run, since `eval_steps` defaults to 50) rendered as
   only a 2.2px dot with no connecting line, often sitting almost exactly on the
   train-loss curve since the values are close — easy to miss. Bumped the marker to a
   larger radius with a dark halo stroke.

Also added this session, before the bugs above: **validation-dataset upload was
entirely missing from the fine-tuning UI** despite the backend already supporting it
(`RunCreateRequest.val_dataset`) — added file-upload and HF-Hub-id fields to
`static_console/index.html`'s new-run form, wired into `submitNewRun()`.

**Immediately before that, this session also fixed the original stuck-run bug** (run
`glassdoor-train`, reported as "stage - saving_adapter and run succeeded steps shows
0/88 and run status is training"): `finetune/app/gpu_control/docker_ctl.py`'s
`resume_containers()` started all allowlisted containers back-to-back before waiting on
any of them (a GPU-memory race, same class as gotcha #20), and `finetune/app/main.py`
never called `logging.basicConfig()` so all INFO-level logs were silently dropped
app-wide (Python's `logging.lastResort` fallback only surfaces WARNING+). Fixed both;
also added `disable_tqdm=True` to `train.py`'s `SFTConfig` plus a defensive
FT_EVENT-line-recovery path in `job_runner.py`, on the well-justified but not
100%-certain hypothesis that tqdm's bare `\r` progress redraws were corrupting the
newline-delimited FT_EVENT parsing and silently dropping per-step log events (this
session's later runs, e.g. `train-glassdoor-2`'s clean 88/88 step log history, are
consistent with that fix having worked). The already-stuck `glassdoor-train` run was
manually recovered (DB status flipped to `succeeded_deploy_failed` + the existing
`redeploy()` API called) and confirmed serving as `ft-glassdoor-train` through the
gateway before this session's teardown.

**Below is the now-torn-down instance's original "Current status" writeup, kept for
reference** (all AWS-side facts — instance ID, IP, container health, live-test results
— describe state that no longer exists post-teardown; the AWS API sweep above is the
authoritative record that it's gone):

Instance `i-021c544946c6e61a9`, EIP `52.201.170.214`, `g6e.xlarge` in
`us-east-1b` (subnet `subnet-025c5812239dbf0b0` — see gotcha #22, `us-east-1a` was out
of capacity again). Deployed this session per user request: full stack **including**
the new `/console/` (platform dashboard) and `/finetune/` (fine-tuning UI), explicitly
**excluding** `bge-m3` (embedding model — user asked for it not to be deployed this
round; `gateway.litellm.embedding_model` is `null`, so Open WebUI RAG/embeddings are
unavailable on this deployment).

All containers confirmed `healthy`/`RestartCount=0`: `vllm-qwen3-coder-30b-a3b`,
`vllm-qwen3-4b`, `finetune`, `console`, `litellm`, `open-webui`, `nginx`, `postgres`,
`redis`, `prometheus`, `grafana`. Live-verified via curl with the regenerated TLS cert
(`llm-stack-cert.pem`): `/healthz`, `/` (Open WebUI), `/portal/`, `/console/`,
`/finetune/`, `:8443/ui/` (LiteLLM admin) all return `200`, and a real
`/v1/chat/completions` call against `qwen3-coder-30b-a3b` through the gateway
succeeded end-to-end. **Not yet done**: opening any of these in an actual browser
(only curl-level verification so far).

**GPU-0 3-way-turned-2-way split, live-tuned this session** (bge-m3 disabled, so only
coder + qwen3-4b share the GPU): combined usage 44.8/46.1 GiB, both stably healthy.
```yaml
qwen3-coder-30b-a3b: { gpu_memory_utilization: 0.76, max_model_len: 16384, max_num_seqs: 64 }
qwen3-4b:            { gpu_memory_utilization: 0.21, max_model_len: 8192,  max_num_seqs: 32, extra_args: ["--enforce-eager"] }
```
Getting `qwen3-4b` stable took 5 rounds of measure-and-adjust (full history in
`stack.yaml`'s comments and gotcha #30) — worth reading before touching either value
again, the margins are tight (~1.3 GiB combined slack out of 46 GiB total).

**Bedrock frontier-fallback (`bedrock-claude-sonnet`) is wired but NOT working —
blocked on an account-level action only the user can complete.** Static credentials
for IAM user `llm-stack-bedrock` are live in `.env`
(`gateway.litellm.aws_credentials_mode: env`). Two IAM policy fixes were applied and
confirmed necessary via live testing (see gotcha #31): the foundation-model resource
ARN needed widening from `us-east-1`-only to all regions (cross-region inference
profiles invoke across regions transparently), and `aws-marketplace:ViewSubscriptions`
+ `aws-marketplace:Subscribe` had to be added. Even after both fixes, and even
testing directly with the **admin** `brijesh` profile (not just the scoped
`llm-stack-bedrock` user), every invocation attempt fails identically:
`AccessDeniedException: Model access is denied due to IAM user or service role is not
authorized to perform the required AWS Marketplace actions ... Your AWS Marketplace
subscription for this model cannot be completed at this time.` This proved it's not
an IAM-policy problem at all (the admin profile hit the same wall) — it's a one-time
**AWS Marketplace subscription + EULA acceptance** for Anthropic models on Bedrock,
which AWS only lets you complete through the **console**, not the CLI/API:
**Console → Bedrock → Model access → Enable specific models → Anthropic Claude Sonnet
4.5 → submit → accept EULA.** `aws bedrock get-foundation-model` already reports this
model `ACTIVE` account-wide, which is a red herring — that reflects general
availability, not this account's subscription status. Once the console step is done,
re-test with:
```bash
curl -sk --cacert llm-stack-cert.pem -H "Authorization: Bearer $LITELLM_MASTER_KEY" \
  -H "Content-Type: application/json" -d '{"model":"bedrock-claude-sonnet","messages":[{"role":"user","content":"Say OK"}],"max_tokens":10,"cache":{"no-cache":true}}' \
  https://52.201.170.214/v1/chat/completions
```

**Update 2026-08-08: the `stack.yaml`/code side of this list is now committed and
pushed** (see the top-of-file update note) — `bge-m3.enabled: false`,
`gateway.litellm.embedding_model: null`, `gateway.litellm.aws_credentials_mode: env`,
`qwen3-coder-30b-a3b`'s `gpu_memory_utilization: 0.76`, and `qwen3-4b`'s
`gpu_memory_utilization: 0.21` / `max_num_seqs: 32` / `extra_args:
["--enforce-eager"]` are all live in git as of commit `400cb2b`. **Still correctly
un-tracked** (secrets, `.env` is gitignored by design, not an oversight): `.env`'s
`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` (Bedrock) and regenerated
`WEBUI_LITELLM_KEY` (`sk-CrKi4OQ8xBrE_QVIqGAPYA` — see gotcha #4, this is a
fresh-Postgres regeneration, the old key in git history is dead). Also two IAM policy
changes applied directly via AWS CLI (not tracked in this repo at all, and not a git
concern either way): the `bedrockpolicy` inline policy on IAM user `llm-stack-bedrock`
now has the widened resource ARN + marketplace actions described above.

**Loose ends carried over from the previous (torn-down) deployment, now resolved or
superseded**: TLS cert regenerated for this IP (`llm-stack-cert.pem` local copy is
current, SAN = `IP:52.201.170.214`, self-signed, expires 2028-11-09).
`E:\hw\opencode.json` **still** points at the long-dead `18.235.60.53` — not updated
this session (out-of-repo file, wasn't asked for).

**How we got here** (condensed history — full detail in the gotchas cited): the
previous instance (`i-097afd476ce518c21`, `100.61.44.25`) ran
`qwen3-coder-30b-a3b` + `bge-m3` + `finetune` fine, then hung solid during the user's
first real QLoRA training attempt (stuck at `loading_base_model`, SSH itself timed out
minutes later, no SSM fallback configured) — leading theory is a first-time ~60GB
*unquantized* bf16 checkpoint download saturating disk I/O (full diagnosis: gotcha
#28). Torn down 2026-08-04 via `teardown.sh --yes` rather than pay for reboot-and-
diagnose time. Before that hang, a real `transformers`/`qwen3_moe` dependency bug in
`finetune/` had been found and fixed (gotcha #27), confirmed on the now-dead instance
but never exercised through a full train→save→hot-load cycle. On 2026-08-07 (pure
local editing, no instance up), the fine-tuning target was switched
`qwen3-coder-30b-a3b` → `qwen3-4b` and the portal/fine-tuning UIs were rebuilt as
static single-file consoles (gotcha #29) — sidesteps gotcha #28's leading suspect
since `qwen3-4b` needs no separate bf16 checkpoint. Later that same day (this
session), the fresh instance above was provisioned and brought fully live, with
`bge-m3` deliberately left out per the user's request. The fine-tuning train→save→
hot-load loop and `vllm_lora.py`'s `load_lora_adapter` call are still the biggest
untested risk in the whole pipeline — nothing in this session touched that path,
verification was limited to chat/portal/console/finetune-UI-loads/Bedrock (see above).

## AWS access

- **AWS CLI profile**: `brijesh` — always `export AWS_PROFILE=brijesh` before AWS calls.
  On git-bash/Windows, also `export MSYS_NO_PATHCONV=1` for calls with leading-slash args.
- **SSH**: `ssh -i deploy/aws/.state/llm-stack-key.pem ubuntu@52.201.170.214` (current
  Elastic IP as of 2026-08-07 — see "Current status"; changes every redeploy).
- **Teardown**: `deploy/aws/teardown.sh` — verified correct (tag-based discovery of
  instance/SG/EIP, both EBS volumes have `DeleteOnTermination=true`). Use it once done
  with any redeploy to stop charges. Confirmed working even against a fully-hung
  instance with no SSH/SSM access (gotcha #28) — `terminate-instances` is a
  hypervisor-level action that doesn't need guest-OS cooperation.

## Previous live deployments (torn down, kept for reference)

No instance is currently live — see "Current status" above for the teardown record.

- **`g6e.xlarge`**, instance `i-021c544946c6e61a9`, EIP `52.201.170.214` — ran
  `qwen3-coder-30b-a3b` + `qwen3-4b` + `finetune` + `console`/`portal` (no `bge-m3`,
  per user request), launched 2026-08-07, torn down same day at user request purely to
  stop charges (not a failure — see "Current status" for the full session writeup,
  including two fine-tuning runs trained/verified/lost-on-teardown and three real
  fine-tuning-UI bugs fixed and live-verified before teardown).
- **`g6e.xlarge`**, instance `i-097afd476ce518c21`, EIP `100.61.44.25` — ran
  `qwen3-coder-30b-a3b` + `bge-m3` + `finetune` (with `--enable-lora`), launched
  2026-08-03, torn down 2026-08-04 after hanging mid-training (see "Current status",
  gotcha #28). Tuning values while it worked: `gpu_memory_utilization: 0.88,
  max_model_len: 32768, max_num_seqs: 128`, `--max-loras 1 --max-lora-rank 32
  --max-cpu-loras 2` (gotcha #26). Decode throughput ~94 tok/s, tool calling confirmed
  on `tool_call_parser: qwen3_coder`, non-thinking by default — all as expected from
  the prior deployment below, not re-measured since nothing changed on the serving
  side this round.
- **`g6e.xlarge`**, instance `i-0f3e32ad0b6b4f26d`, EIP `32.193.88.243` — first
  deployment of `qwen3-coder-30b-a3b` (MoE, FP8) + `bge-m3`, swapped in 2026-07-26 to
  fix gotcha #21's "chat grays out" slowness (decode throughput scales with active
  params, not total — confirmed ~94 tok/s vs the prior dense model's ~16-17 tok/s).
  Tool calling confirmed on `tool_call_parser: qwen3_coder`; non-thinking by default
  confirmed via a live completion. Torn down before the next redeploy above (exact
  teardown session not recorded in this file).
- **`g6e.xlarge`**, instance `i-0ac190b2d8c0fbffc`, IP `13.217.184.112` — ran
  `qwen3-6-27b` (dense) + `bge-m3`, torn down 2026-07-25 after validation.
- **`g4dn.xlarge`**, IP `18.235.60.53` — the original T4 deployment, torn down
  earlier still.

## URLs

**Live now at `52.201.170.214`** (see "Current status" — all rows below curl-verified
this session, `200` on every path; no service has been opened in an actual browser
yet):

| Service | URL | Notes |
|---|---|---|
| Open WebUI | `https://52.201.170.214/` | main chat UI |
| Platform console | `https://52.201.170.214/console/` | read-only usage/routing/cost dashboard |
| Fine-tuning UI | `https://52.201.170.214/finetune/` | `finetune.enabled: true` |
| Portal landing page | `https://52.201.170.214/portal/` | static, always on |
| LiteLLM admin UI | `https://52.201.170.214:8443/ui/` | **dedicated port** — do not try `/ui` on 443, see gotcha #1 |
| Grafana | `https://52.201.170.214/grafana/` | login: `GRAFANA_ADMIN_USER`/`GRAFANA_ADMIN_PASSWORD` in `.env` |
| API gateway (OpenAI-compatible) | `https://52.201.170.214/v1/` | LiteLLM proxy |
| Health check | `https://52.201.170.214/healthz` | |

TLS is self-signed (`stack.yaml: stack.tls.mode: self-signed`); the cert's SAN must be
regenerated to cover each new deployment's Elastic IP. **Current** (regenerated
2026-08-07): SAN = `IP:52.201.170.214`, expires 2028-11-09. Local trust copy (e.g. for
`NODE_EXTRA_CA_CERTS`) at `E:\LLMStack\llm-stack-cert.pem` is current, matches. To
regenerate for a future IP: `openssl req -x509 -nodes -newkey rsa:2048 -keyout
data/nginx/certs/privkey.pem -out data/nginx/certs/fullchain.pem -days 825 -subj
"/CN=$IP" -addext "subjectAltName=IP:$IP"` on the instance (overwrite, not
`scripts/tls.sh` — that skips regeneration if a cert file already exists), then
`compose exec nginx nginx -s reload`, then `scp` the new `fullchain.pem` down as the
local trust copy.

Credentials (master key, Grafana admin password, DB passwords, virtual LiteLLM keys)
live in `.env` — never duplicated here. `WEBUI_LITELLM_KEY` in `.env` is the key Open
WebUI itself uses against LiteLLM (see gotcha #4 for how it must be created) —
**current value `sk-CrKi4OQ8xBrE_QVIqGAPYA` was regenerated 2026-08-07 against this
instance's fresh Postgres**, any older key in git history or memory is dead.

## opencode integration

`E:\hw\opencode.json` is configured with a custom `@ai-sdk/openai-compatible` provider
— **still points at the old, long-dead IP `18.235.60.53`**; needs updating to
`52.201.170.214` to work against the current deployment (not yet done this session —
out-of-repo file, hasn't been requested). Uses a dedicated LiteLLM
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

26. **Enabling `--enable-lora` on a MoE model is a two-stage memory problem,
    and the two stages fail with different, easily-confused error signatures.**
    Found getting `qwen3-coder-30b-a3b` (MoE) to serve LoRA adapters for the
    fine-tuning UI (task: enable QLoRA fine-tuning):
    - **Stage 1 — LoRA weight-buffer allocation, happens during model load,
      is NOT governed by `gpu_memory_utilization` at all.** vLLM's fused-MoE
      LoRA implementation (logged as `"MoE model detected. Using fused MoE
      LoRA implementation."`) allocates `w13`/`w2` LoRA A/B weight-buffer
      tensors sized by `max_loras * max_lora_rank` **per expert, per MoE
      layer** — far larger than a dense model's LoRA footprint, which only
      scales with hidden_size. At the presets' original `--max-loras 4
      --max-lora-rank 64`, this OOM'd outright (`torch.OutOfMemoryError`
      inside `create_lora_weights`/`_create_lora_a_weights`, ~42.46 GiB in
      use of 44.39 GiB, only ~122 MiB free, needed 128 MiB+ more).
      **Proved** `gpu_memory_utilization` was irrelevant here by lowering it
      0.85 → 0.80 and getting a **byte-for-byte identical** OOM (same exact
      numbers) — confirmed via `docker inspect --format '{{.Args}}'` that the
      new value really was applied. The actual fix was cutting `--max-loras`
      to `1` (one hot adapter — fine for a self-hosted single-user setup) and
      `--max-lora-rank` to `32` (2x headroom over the finetune UI's default
      training rank of 16) in `scripts/render.py`'s `_vllm_command()` — this
      cut the LoRA buffer footprint enough to load cleanly. Any change to
      this ceiling must be mirrored by hand in `finetune/app/schemas.py` and
      `finetune/app/training/train.py`'s `MAX_LORA_RANK` constants (both
      files document this "kept in sync by hand" contract already, per their
      own comments) — an adapter trained above the serving ceiling would
      train fine but fail to hot-load into vLLM afterward.
    - **Stage 2 — ordinary KV-cache sizing, happens after LoRA loading
      succeeds, IS governed by `gpu_memory_utilization` as normal.** Once
      stage 1 was fixed, the *next* startup attempt got past
      `create_lora_weights` cleanly but then failed with a completely
      different, much friendlier error: `ValueError: To serve at least one
      request with the model's max seq len (32768), (3.0 GiB KV cache is
      needed, which is larger than the available KV cache memory (1.04
      GiB)... Try increasing gpu_memory_utilization`. This is the ordinary,
      well-understood gotcha #13-style budget problem — fixed by raising
      `gpu_memory_utilization` from `0.80` to `0.88` (freed KV cache memory
      recovered from 1.04 GiB to 4.59 GiB — comfortably over the 3.0 GiB
      floor). **The lesson**: if enabling LoRA on a MoE model crashes, check
      which stage the traceback is in (`create_lora_weights`/fused-MoE-LoRA
      vs. `_check_enough_kv_cache_memory`/ordinary KV sizing) before
      reaching for `gpu_memory_utilization` — it only fixes the second one.
    - **Final working values** for `qwen3-coder-30b-a3b` + `bge-m3` +
      `finetune`'s `--enable-lora`, all containers `healthy`/`restarts=0`,
      combined GPU usage 42.4/46.1 GiB: `gpu_memory_utilization: 0.88`,
      `max_model_len: 32768`, `max_num_seqs: 128`, `--max-loras 1
      --max-lora-rank 32 --max-cpu-loras 2`. Tuned to this specific
      model+GPU+LoRA-config combination — retune (gotcha #13's measure-and-
      adjust) if any of those change.

27. **`finetune/`'s Python environment is fully independent of `vllm/`'s** —
    different Docker images, different dependency sets — and this bit the
    first real training run through the fine-tuning UI. `finetune/
    requirements.txt` had `transformers==4.46.3` (Nov 2024), which predates
    all Qwen3/Qwen3-MoE architecture support (added ~4.51.0, Apr 2025).
    Training against `Qwen/Qwen3-Coder-30B-A3B-Instruct` (architecture
    `qwen3_moe`) failed at `loading_base_model` with `The checkpoint you are
    trying to load has model type 'qwen3_moe' but Transformers does not
    recognize this architecture.` — even though the `vllm` container had
    long been running a new-enough transformers to serve the same model fine.
    - **Fix**: bumped `transformers` 4.46.3→4.57.6, `peft` 0.13.2→0.19.1,
      `trl` 0.12.1→0.29.1, `accelerate` 1.1.1→1.14.0, `bitsandbytes`
      0.44.1→0.49.2, `datasets` 3.1.0→3.6.0, `huggingface_hub`
      0.26.2→0.34.4 — deliberately the *last stable version before each
      package's next major bump* (not the newest, e.g. not transformers 5.x
      or trl 1.x), to limit API-breakage risk while still clearing the
      qwen3_moe floor.
    - **Trap**: testing this with `pip install --dry-run` against a bare
      Python with no torch preinstalled is misleading — pip freely resolved
      **torch-2.13.0 + a full CUDA 13.x toolkit** as transitive deps of
      peft's/accelerate's/trl's loosely-bounded `torch>=1.13.0` constraints,
      which would have broken `finetune/Dockerfile`'s pinned
      `pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime` base image (exactly
      what `requirements.txt`'s own comment warns against). The correct test
      is `docker run --rm pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime pip
      install --dry-run ...` — run *inside* a container of the actual base
      image, so the already-installed torch 2.5.1 satisfies those
      constraints and pip leaves it alone. Confirmed: `torch` did not even
      appear in the "Would install" list once tested this way.
    - **trl 0.12.1→0.29.1 broke two APIs `train.py` used** — found by
      `inspect.signature()` on the actual installed classes inside the base
      image, not by guessing: `SFTTrainer.__init__` no longer accepts
      `tokenizer=` (removed; use `processing_class=`, present since ~trl
      0.13), and `SFTConfig.__init__` no longer accepts `max_seq_length=`
      (renamed to `max_length=`). Both fixed in
      `finetune/app/training/train.py`. Every other param `train.py` sets on
      `SFTConfig` (`dataset_text_field`, `packing`, `eval_strategy`, etc.)
      was verified still present before considering the upgrade safe.
    - Rebuilt via `compose $(active_profiles) build finetune` then
      `--force-recreate --no-deps finetune` (gotcha #5); container reached
      `healthy`/`restarts=0` on the new image. **Not yet confirmed against a
      real end-to-end training run** at time of writing — the previous
      failed run used `finetune/sample_datasets/coding_qa_sample.jsonl` (20
      examples, no eval split); re-running that exact job is the next
      verification step.

28. **A QLoRA training run stuck at `loading_base_model` can wedge the entire host, not
    just the training subprocess — and the UI's "cancel" doesn't reliably recover it.**
    On the redeployed `i-097afd476ce518c21`/`100.61.44.25` instance (2026-08-03), the
    user reported a training run sitting at `loading_base_model` (20 train / 0 eval
    examples) for far longer than expected and hit cancel. Minutes later, both the
    Grafana/LiteLLM URLs and SSH itself were unreachable — SSH failed with "Connection
    timed out during banner exchange" (a real hang, not just slow) even from tooling
    that had SSHed in successfully moments before. AWS's own instance/system status
    checks still reported "passed" (they only check hypervisor-level reachability, not
    that user-space daemons like sshd respond), but CloudWatch `CPUUtilization`
    reporting had stopped dead partway through the session with no further datapoints —
    the clearest signal something inside the guest OS had actually wedged. No SSM Agent
    fallback was available (IAM instance-profile role for Session Manager isn't
    configured on this account/deploy — see `provision.sh`'s open items). Root cause
    was never confirmed (no shell access), but the leading suspect: QLoRA training
    needs the base model's **unquantized** bf16 checkpoint (`training_hf_repo` in the
    preset, e.g. `Qwen/Qwen3-Coder-30B-A3B-Instruct`, ~60GB+ for this model) which is
    *separate* from the FP8 checkpoint vLLM already has cached — a first-time run
    triggers a large, slow download that can saturate disk I/O or fill the disk
    entirely, and `docker exec`/subprocess-based cancel in `job_runner.py` may not
    actually kill an in-flight HF Hub download thread, leaving it running (and the box
    degrading) even after the UI shows the run cancelled. **Recovery attempted**: AWS
    hypervisor-level `terminate-instances` still works even when the guest OS is fully
    unresponsive (it doesn't require guest cooperation) — used to tear down rather than
    debug a box with zero shell access. **For next redeploy**: budget real wall-clock
    time and disk headroom for the first bf16 checkpoint download before kicking off a
    training run (gotcha #15's "provisioning is dominated by download time" logic
    applies here too, just mid-session instead of at boot), and if `loading_base_model`
    runs unusually long, check `df -h`/`free -h` over SSH *before* cancelling from the
    UI — cancelling a wedged download may not actually free anything.

29. **Fine-tuning target model swapped `qwen3-coder-30b-a3b` → `qwen3-4b`, and both the
    portal and fine-tuning UI were rebuilt as static single-file consoles — all done
    2026-08-07, purely local edits, no AWS instance involved.**
    - **Why `qwen3-4b`**: user asked to fine-tune a small model instead of the 30B MoE.
      `configs/models/qwen/qwen3-4b-instruct.yaml` has **no `training_hf_repo`
      override**, so `scripts/render.py`'s fallback (`merged.get("training_hf_repo") or
      merged["hf_repo"]`) resolves training to `Qwen/Qwen3-4B-Instruct-2507` — the exact
      same repo already cached for serving. This means a QLoRA run against `qwen3-4b`
      downloads **zero** extra checkpoint weight, directly sidestepping gotcha #28's
      leading suspect (the ~60GB *separate* unquantized bf16 download that's believed to
      have wedged the last host). `qwen3-4b` is also dense, not MoE, so gotcha #26's
      fused-MoE LoRA weight-buffer blowup doesn't apply to it at all — its LoRA memory
      footprint is the ordinary, small, hidden-size-scaled kind.
    - **`stack.yaml` changes**: `finetune.base_model: qwen3-4b` (was
      `qwen3-coder-30b-a3b`); `models[].qwen3-4b.enabled: true` (re-enabled — it had been
      disabled since the `qwen3-6-27b`→`qwen3-coder-30b-a3b` swap, see "Previous live
      deployments"); `render.py`'s `lora_enabled = cfg.finetune.enabled and m.id ==
      cfg.finetune.base_model` auto-derivation means `--enable-lora
      --max-lora-rank 32 --max-loras 1 --max-cpu-loras 2` moved onto `qwen3-4b`'s vLLM
      command automatically and dropped off `qwen3-coder-30b-a3b`'s — no manual per-model
      toggle needed, confirmed via `grep` on the re-rendered `generated/docker-compose.yaml`.
    - **New first-guess 3-way GPU-0 split** (not live-tuned — no instance exists to
      measure against; do the gotcha #13 measure-and-adjust pass on next real deploy):
      ```yaml
      qwen3-coder-30b-a3b: { gpu_memory_utilization: 0.70, max_model_len: 16384, max_num_seqs: 64 }  # was 0.88/32768/128 while it carried LoRA
      qwen3-4b:            { gpu_memory_utilization: 0.22, max_model_len: 8192,  max_num_seqs: 64 }  # re-enabled, now carries LoRA
      bge-m3:              { gpu_memory_utilization: 0.06 }  # unchanged
      ```
      Combined nominal 0.98 — under 1.0 but untested; these numbers happen to match
      gotcha #13's old `qwen3-6-27b`/`qwen3-4b`/`bge-m3` trio values almost exactly
      (same GPU class, same rough footprint pattern), which is *why* they were chosen as
      the starting guess, not because they've been verified for this specific trio.
    - **UI rebuild**: `finetune/app/static_console/index.html` (new, single self-contained
      file, no build step, styled after the project's existing look-and-feel per explicit
      instruction not to deviate) replaces the old `finetune/frontend/` React/Vite SPA as
      what's actually served. `finetune/app/main.py` was changed to mount it:
      `app.mount("/finetune", StaticFiles(directory=..., html=True), ...)` in place of the
      old `frontend/dist` mount. The old `finetune/frontend/` tree and its build stage in
      `finetune/Dockerfile` are still present and still run on every image build —
      dormant/wasted build time, not deleted (deletion wasn't requested). A companion
      static portal landing page (`gateway/portal/index.html`, new) was added and wired
      into `gateway/nginx/nginx.conf.j2` as its own `location /portal/ { alias
      /usr/share/nginx/portal/; ... }` block — static, no backend dependency, always on
      regardless of which profiles are enabled.
    - **Contract verification performed** (source-level only, nothing live): every
      endpoint the new `static_console/index.html`'s JS calls was cross-checked line-by-
      line against the real backend — `finetune/app/schemas.py` (field names on
      `RunCreateRequest`/`RunResponse`/`DatasetUploadResponse`/`MetricEvent`),
      `finetune/app/routers/runs.py` (`POST /finetune/api/runs`, `GET .../runs`,
      `GET .../runs/{id}`, `POST .../runs/{id}/cancel`, `POST .../runs/{id}/redeploy`),
      `finetune/app/routers/datasets.py` (`POST /finetune/api/datasets/upload`),
      `finetune/app/routers/stream.py` (`GET /finetune/api/runs/{id}/stream`, SSE event
      names `metric`/`ping`/`end`). All confirmed matching. **What was NOT verified**:
      anything requiring a live server — no browser has opened `/finetune/` or `/portal/`
      against a running deployment this session (none exists), and
      `finetune/app/deploy/vllm_lora.py`'s `POST /v1/load_lora_adapter` call (the step
      that actually hot-loads a finished adapter into vLLM) remains hand-unverified
      against a real vLLM server — its own docstring says as much. This is the single
      biggest untested risk in the whole fine-tuning pipeline, independent of the model
      swap above, and predates this session's changes.

30. **Getting `qwen3-4b` stable alongside `qwen3-coder-30b-a3b` (no `bge-m3` this
    round) took 5 rounds of measure-and-adjust, and the failure modes formed a clear
    escalation ladder worth recognizing on sight next time:**
    - `gpu_memory_utilization: 0.22`, CUDA graphs on → raw, unfriendly
      `torch.AcceleratorError: CUDA error: out of memory` during CUDA graph capture
      (`capture_end`). vLLM's own memory budget estimate does not fully account for
      LoRA-kernel + graph-capture peak memory — this is a *different* failure class
      than ordinary KV-cache underbudgeting (gotcha #13) and won't be caught by
      lowering `gpu_memory_utilization` alone if graphs stay on.
    - `0.15`, CUDA graphs still on → cleared the capture-time OOM, but
      `ValueError: No available memory for the cache blocks` — weights alone (~8GiB
      for this dense 4B bf16 model, larger than it sounds because LoRA is enabled)
      ate nearly the entire 0.15 (6.9GiB) budget, leaving nothing for KV cache.
    - Added `extra_args: ["--enforce-eager"]` (passed straight through by
      `scripts/render.py`'s `_vllm_command()`, valid per `scripts/schema.py`'s
      `extra_args: Optional[list[str]]`) to skip CUDA graph capture entirely — this
      removes *both* the graph-capture OOM class above and the VRAM the graphs
      themselves would have consumed, at the cost of some per-token decode latency.
      Combined with `0.19`, got past both prior failures into vLLM's normal friendly
      KV-cache-sizing error: `1.12 GiB KV cache is needed ... available KV cache
      memory (0.38 GiB)` — ordinary gotcha #13 territory now, ~0.75 GiB short.
    - `0.23` overshot the *other* ceiling: vLLM's startup free-memory check failed
      with exact numbers, `Free memory on device cuda:0 (9.98/44.39 GiB) on startup
      is less than desired GPU memory utilization (0.23, 10.21 GiB)` — coder's
      real-time usage only leaves ~9.98 GiB free at that moment.
    - **Final working value: `0.21`**, computed as the window between the two
      bracketing failures (≥0.207 for weights+min KV cache, ≤0.225 for the free-
      memory ceiling) — landed with some margin either side. Both containers
      `healthy`/`RestartCount=0`, combined GPU usage 44.8/46.1 GiB (~1.3 GiB slack).
      **Lesson**: when a colocated vLLM container OOMs, check whether the error is
      the raw CUDA-graph-capture kind or the friendly KV-cache/free-memory kind
      *before* just nudging `gpu_memory_utilization` — the graph-capture kind needs
      `--enforce-eager` (or fewer max_num_seqs / lower rank), not just a smaller
      fraction, since it isn't governed by that setting the way ordinary KV sizing
      is (same theme as gotcha #26's two-stage LoRA lesson, different mechanism).

31. **The Bedrock frontier-fallback IAM setup needed two real policy fixes, but even
    fully correct IAM still isn't sufficient — first-time use of an Anthropic model on
    Bedrock also requires a one-time, console-only AWS Marketplace subscription.**
    - **Fix 1**: the `llm-stack-bedrock` IAM user's inline policy scoped the
      foundation-model resource ARN to `us-east-1` only
      (`arn:aws:bedrock:us-east-1::foundation-model/...`), but the request actually
      failed against `us-east-2`:
      `User: .../llm-stack-bedrock is not authorized to perform: bedrock:InvokeModel
      on resource: arn:aws:bedrock:us-east-2::foundation-model/...`. Cause: the
      cross-region inference profile
      (`us.anthropic.claude-sonnet-4-5-20250929-v1:0`) transparently routes across
      multiple underlying regions, so a single-region resource ARN is too narrow.
      Fixed by widening the foundation-model resource ARN to all regions
      (`arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-5-20250929-v1:0`),
      keeping the inference-profile ARN itself scoped to `us-east-1`.
    - **Fix 2**: after fix 1, a *new* error appeared —
      `AccessDeniedException: ... not authorized to perform the required AWS
      Marketplace actions (aws-marketplace:ViewSubscriptions, aws-marketplace:Subscribe)`.
      Added both actions with `Resource: "*"` to the same inline policy (confirmed
      via `aws iam simulate-principal-policy` that they now evaluate `allowed`).
    - **Still blocked after both fixes** — identical error persisted. Debugged by
      calling `aws bedrock-runtime invoke-model` directly, first with the scoped
      `llm-stack-bedrock` credentials (same error, ruling out LiteLLM-side caching),
      then with the full-admin `brijesh` profile (**identical error even for an
      admin**) — proving this isn't an IAM-policy gap at all. Root cause: AWS
      requires a one-time **Marketplace subscription + EULA acceptance** per account
      for third-party (Anthropic) models on Bedrock, completable only via **Console
      → Bedrock → Model access → Enable specific models → accept EULA** — no
      CLI/API path exists for this step, regardless of IAM permissions. `aws bedrock
      get-foundation-model` reporting the model `ACTIVE` is a red herring — that's
      general availability, not this account's subscription status. Re-test command
      is in "Current status" above.

## Not yet done / open items

See "Current status" at the top for the live deployment's full picture (instance/IP,
what's deployed, what's uncommitted). Items below are the genuinely still-open threads:

- **Bedrock frontier-fallback needs a manual AWS Console step before it can work at
  all**, regardless of any further IAM/code changes — see gotcha #31 and "Current
  status" for the exact console path and a ready-to-run re-test curl command. This is
  now the top blocker on the fallback feature; nothing further to fix programmatically.
- **Fine-tuning UI has never completed a full train→deploy cycle even once.** The
  `--enable-lora` serving side is solved and was live-verified (gotcha #26), though
  that verification was against `qwen3-coder-30b-a3b` before the 2026-08-07 swap to
  `qwen3-4b` (gotcha #29) — not yet re-verified against the new target, and not
  attempted at all this session (no training run was kicked off — this session's work
  was deployment/infra only). `vllm_lora.py`'s `load_lora_adapter` call remains the
  top unverified risk for closing this loop (gotcha #29).
- **`/portal/`, `/console/`, `/finetune/`, and the main chat UI have only been
  curl-verified (`200` on every path), never opened in an actual browser** against
  this live deployment — see "Current status".
- **The 2-way GPU-0 split for `qwen3-coder-30b-a3b` + `qwen3-4b` is now live-tuned and
  confirmed stable** (gotcha #30, both containers `healthy`, ~1.3 GiB combined slack)
  — no longer an open item, but the margin is tight enough that any future change to
  either model's config should re-read gotcha #30 first rather than eyeballing it.
- `E:\hw\opencode.json` needs its IP updated to `52.201.170.214` — still points at a
  long-dead IP (`18.235.60.53`), out-of-repo file, not touched automatically, not
  requested this session.
- Rate-limiter non-enforcement finding from an earlier investigation (nginx) —
  documented, non-blocking, not revisited since.
- Consider folding the now-fixed issues (gotchas #4, #10, #11, #13, #14, #16, #17,
  #22, #23, #24) back into `deploy/aws/user-data.sh` / `provision.sh` /
  `docs/QUICKSTART.md` so a fresh deploy doesn't have to rediscover them by hand again
  — the `--budget 0` docs bug (#4), the missing-8443-ingress-rule gap (#16), the
  AZ/subnet gap (#22), and the containerd-storage-location trap (#23) in particular
  cost real time and would hit anyone following the repo as shipped. Now doubly worth
  doing since every redeploy from here starts from scratch again.
- Gotcha #21 (slow single-request throughput + default invisible reasoning) is
  effectively resolved in practice by the `qwen3-coder-30b-a3b` model swap, but the
  two underlying root causes (untuned FP8 GEMM kernel for this exact L40S shape,
  default-on thinking mode) were never actually fixed — would resurface if a dense
  model is redeployed here again.
