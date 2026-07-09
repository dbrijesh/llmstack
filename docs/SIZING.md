# SIZING.md — VRAM planning for `llm-stack` model presets

This document explains how much GPU memory each preset in `configs/models/`
actually needs, how the numbers are derived, what quantization buys you, and
how to run the handful of presets that are too large to fit on a single
node. It exists so operators can pick hardware *before* discovering the hard
way that a model doesn't fit — `scripts/schema.py`'s VRAM-overcommit
validator (the `hardware.gpu_memory_gb` check) uses the same `vram.weights_gb`
figures documented here.

**None of the numbers below are exact.** They are derived from published
parameter counts and standard dtype byte-widths, rounded up for safety.
Always leave headroom, and treat anything marked "best-effort" with extra
caution — verify against the model's actual `config.json` before committing
hardware spend.

---

## 1. Preset table

| Preset | Params (total/active) | dtype | quant | weights_gb | min_gpus | recommended_gpu_vram_gb | Notes |
|---|---|---|---|---|---|---|---|
| `qwen/qwen3-4b-instruct` | 4B dense | bf16 | none | 8 | 1 | 16 | Fits T4/L4/A10; awq/fp8 for 8GB cards |
| `qwen/qwen3-14b` | 14B dense | bf16 | none | 28 | 1 | 48 | Fits A6000/L40S/A100-40GB |
| `qwen/qwen3-32b` | 32B dense | bf16 | none | 64 | 2 | 80 | 2x80GB or 4x40GB; AWQ ~18GB |
| `qwen/qwen3-coder-30b-a3b-instruct` | 30.5B / 3.3B active (MoE) | bf16 | none | 61 | 1 | 80 | All experts resident; coder-tuned |
| `google/gemma-3-4b-it` | ~4.3B dense | bf16 | none | 9 | 1 | 16 | Gated; needs HF_TOKEN |
| `google/gemma-3-27b-it` | 27B dense | bf16 | none | 54 | 1 | 80 | Gated; AWQ ~15GB fits 24GB |
| `deepseek-ai/deepseek-r1-distill-qwen-14b` | 14B dense | bf16 | none | 28 | 1 | 48 | Reasoning traces, budget KV cache generously |
| `deepseek-ai/deepseek-r1-distill-qwen-32b` | 32B dense | bf16 | none | 64 | 2 | 80 | Reasoning traces, budget KV cache generously |
| `deepseek-ai/deepseek-v3` | 671B / 37B active (MoE) | bf16 compute | fp8 | 688 | 16 | 80 | **Multi-node** — see §4 |
| `zhipuai/glm-4-9b-chat` | 9B dense | bf16 | none | 18 | 1 | 24 | `trust_remote_code: true` |
| `zai-org/glm-4.5-air` | ~106B / ~12B active (MoE) | bf16 | none | 212 | 4 | 80 | 4x80GB minimum |
| `moonshotai/kimi-k2-instruct` | ~1T / ~32B active (MoE) | bf16 compute | fp8 | 1000 | 16 | 80 | **Multi-node**, best-effort — see §4 & §5 |
| `minimaxai/minimax-m1` | ~456B / ~45.9B active (MoE) | bf16 | none | 912 | 16 | 80 | **Multi-node**, best-effort |
| `minimaxai/minimax-m2` | ~230B / ~10B active (MoE, best-effort) | bf16 | none | 460 | 4 (floor; prefer 8) | 80 | best-effort figures, verify before deploying |
| `hugging-quants/llama-3.3-70b-instruct-awq-int4` | 70B dense | fp16 compute | awq (int4) | 40 | 2 | 40 | 2xA100-40GB; the catalog's AWQ example |
| `baai/bge-m3` | ~568M dense | bf16 | none | 2 | 1 | 8 | Embedding model, can colocate |

`weights_gb` is what `hardware.gpu_memory_gb` validation in `scripts/schema.py`
checks against (split evenly across `gpus:` per model). It intentionally
does **not** include KV cache — see §2 for why that's a separate budget.

---

## 2. The VRAM math

Total VRAM a running vLLM instance needs breaks into two pools:

```
total_vram_needed ≈ weights_footprint + kv_cache_footprint + activation/overhead
```

### 2.1 Weights footprint

```
weights_gb ≈ total_params * bytes_per_param
```

Byte widths by dtype/quantization:

| dtype/quant | bytes/param | notes |
|---|---|---|
| float32 | 4 | essentially never used for serving |
| bfloat16 / float16 | 2 | the default for most presets in this catalog |
| fp8 | ~1 | plus small per-block scale tensors, so slightly over 1 |
| awq / gptq (int4) | ~0.5 | plus scales/zero-points overhead, so slightly over 0.5 |
| bitsandbytes (int8) | ~1 | plus overhead |

For **MoE models**, use *total* params, not active params — every expert
must be resident in VRAM even though only a subset is used per token. Active
params determine compute cost (and therefore throughput/latency), not memory
footprint. This is why `qwen3-coder-30b-a3b` (30.5B total, 3.3B active)
needs ~61GB of weight VRAM despite being fast to run — same memory class as
a 30B dense model, but with dense-32B-model throughput.

For TP (tensor parallelism) across `tensor_parallel_size` GPUs, weights
shard roughly evenly:

```
per_gpu_weights_gb ≈ weights_gb / tensor_parallel_size
```

### 2.2 KV cache footprint (approximate)

The KV cache holds the attention keys/values for every token in every
in-flight sequence. Its size is:

```
kv_cache_bytes ≈ 2 * num_layers * hidden_size * (num_kv_heads / num_attention_heads)
                  * max_model_len * max_num_seqs * bytes_per_element
```

Where:
- `2` accounts for storing both K and V.
- `num_layers`, `hidden_size`, `num_attention_heads` come from the model's
  `config.json`.
- `num_kv_heads / num_attention_heads` is the GQA (grouped-query attention)
  ratio — models using GQA/MQA (most modern LLMs) shrink this well below 1,
  dramatically cutting KV cache size vs. classic multi-head attention where
  the ratio is 1.
- `max_model_len` is the context window vLLM is configured for.
- `max_num_seqs` is the maximum number of concurrent sequences vLLM will
  batch.
- `bytes_per_element` is 2 for bf16/fp16 KV cache (`kv_cache_dtype: auto`
  typically matches model dtype), or 1 for `kv_cache_dtype: fp8`.

**This formula is illustrative, not per-model-exact.** It's meant to show
*why* `max_model_len * max_num_seqs` is the lever that trades context/
concurrency against memory — not to be plugged in as a precise sizing tool
without the model's real config values. Two practical takeaways:

1. Doubling `max_model_len` or `max_num_seqs` roughly doubles KV cache
   footprint (they're multiplicative, not additive).
2. Reasoning models (DeepSeek-R1 distills, hybrid-thinking Qwen3/MiniMax)
   burn far more tokens per response than a plain chat model before
   producing a final answer — budget `max_num_seqs` more conservatively for
   them at a given `max_model_len`, or you'll see preemptions under load.

### 2.3 Why `gpu_memory_utilization` exists

vLLM doesn't let you set `kv_cache_bytes` directly — instead you set
`gpu_memory_utilization` (a fraction of total GPU memory vLLM is allowed to
claim), and vLLM computes:

```
kv_cache_budget = (gpu_memory_utilization * gpu_total_vram) - weights - activation_overhead
```

then sizes its KV cache blocks to fit that budget, capped by
`max_model_len` and `max_num_seqs`. This is why every preset sets
`gpu_memory_utilization` to something like 0.85-0.90 rather than 1.0: CUDA
context, activation buffers, and other processes on the box all need a
slice too.

**Practical rule of thumb:** if `weights_footprint` alone exceeds ~70-80% of
total VRAM, you have little to no room left for KV cache regardless of what
`gpu_memory_utilization` you set — this is exactly what
`schema.py`'s `_vram_budget` validator flags (weights alone exceeding
`hardware.gpu_memory_gb`, before KV cache is even counted).

---

## 3. Quantization tradeoffs

All four quantization modes supported by `quantization:` in a preset
(`awq`, `gptq`, `fp8`, `bitsandbytes`) trade weight precision for a smaller
memory footprint and (usually) higher throughput. None of them are free —
pick based on what you're optimizing for.

| Method | Typical bits/param | Size vs bf16 | Quality impact | Throughput | Best for |
|---|---|---|---|---|---|
| **fp8** | 8 | ~50% | Smallest quality loss of the four; often near-lossless for chat/instruct tasks | Fast — native tensor-core support on Hopper/Ada; minimal dequant overhead | H100/L40S/Ada-class GPUs; models shipped natively in fp8 (DeepSeek-V3, Kimi-K2) |
| **awq** (Activation-aware Weight Quantization) | 4 | ~25-30% | Low-to-moderate loss; AWQ specifically protects "salient" weight channels identified from activation statistics, so it degrades more gracefully than naive int4 | Good — dedicated CUDA kernels in vLLM | Fitting large dense models (like the 70B Llama preset) onto fewer/smaller GPUs |
| **gptq** | 4 (also 3/8 supported by some kernels) | ~25-30% | Similar ballpark to AWQ; calibration-based (layer-wise reconstruction error minimization), sometimes slightly behind AWQ on modern kernels but very mature tooling/ecosystem | Good | Same use case as AWQ; pick based on which quantized checkpoint is actually published for your model |
| **bitsandbytes** | 8 or 4 (NF4) | ~50% (int8) or ~25% (NF4) | int8 is close to lossless; NF4 has more visible degradation than AWQ/GPTQ at the same bit width, but requires no separate pre-quantized checkpoint — quantizes on load from the original bf16 weights | Slower — dequantizes on the fly, no dedicated fused kernels the way AWQ/GPTQ have | Quick experimentation when no pre-quantized checkpoint exists yet, or when disk space for a second checkpoint isn't available |

General guidance:

- **Prefer a model-native fp8 checkpoint when one exists** (DeepSeek-V3,
  Kimi-K2 both ship this way) — it was validated by the model authors and
  needs no separate quantized repo.
- **Prefer AWQ/GPTQ over bitsandbytes for production serving** of a dense
  model when a pre-quantized checkpoint is available (e.g. the
  `hugging-quants/llama-3.3-70b-instruct-awq-int4` preset) — dedicated
  kernels give real throughput, not just memory savings.
- **Use bitsandbytes for one-off/dev use** where convenience beats
  throughput, since it quantizes any bf16 checkpoint on the fly with no
  separate download.
- **Always re-validate quality** on your actual workload after switching
  quantization — the "expected" degradation above is a generalization;
  some tasks (long-form reasoning, precise math, code) are more sensitive
  to precision loss than casual chat.
- Quantization shrinks the **weights** footprint; it does not automatically
  shrink KV cache (set `kv_cache_dtype: fp8` separately if you want that
  too — note this is a distinct precision knob from `quantization:`, which
  only affects the weights).

---

## 4. Advanced: multi-node vLLM with Ray

Three presets in this catalog — `deepseek-ai/deepseek-v3`,
`moonshotai/kimi-k2-instruct`, and `minimaxai/minimax-m1` — do not fit on a
single node under any realistic GPU configuration. Bringing them up requires
a Ray cluster spanning multiple machines, with vLLM running as a Ray-managed
distributed job on top. This is meaningfully more operational work than the
single-node presets in this catalog, hence "advanced."

### 4.1 Why Ray, and why this isn't render.py's job

`scripts/render.py` generates a Docker Compose file where each model is one
container on one host. That model works fine for tensor-parallel-only
setups within a single node (e.g. `qwen3-32b` at TP=2 on a 2-GPU box), but
it has no concept of "this container's peers live on a different physical
machine." Multi-node bring-up is inherently a **deploy-time** concern, not
something a single `stack.yaml` model entry can fully describe — you still
author the preset (`tensor_parallel_size`, `pipeline_parallel_size`,
`extra_args`) the normal way, but *launching* it is a manual (or
custom-scripted) multi-host procedure outside `./llmstack up`.

The topology used by the DeepSeek-V3 and Kimi-K2 presets is **TP=8 x PP=2**
across two 8-GPU nodes:

- **Tensor parallelism (TP=8)** shards each layer's weights and compute
  across the 8 GPUs *within* a node. TP requires an all-reduce after nearly
  every layer, which is latency-sensitive — keeping it inside a node lets it
  ride NVLink/NVSwitch instead of a network link.
- **Pipeline parallelism (PP=2)** splits the *stack of layers* across the
  two nodes — node A holds the first half of the transformer's layers,
  node B holds the second half. PP only needs to pass activations forward
  (and gradients backward, irrelevant for inference) at the single boundary
  between the two halves, which is far more tolerant of ordinary
  datacenter networking (RoCE/InfiniBand recommended, but the bandwidth
  requirement is orders of magnitude lower than what TP needs).

This is why the presets set `tensor_parallel_size: 8` and
`pipeline_parallel_size: 2` rather than, say, `tensor_parallel_size: 16` —
16-way TP across two nodes would put the all-reduce traffic on the
inter-node network and tank throughput.

### 4.2 Bring-up sequence

On the head node:

```bash
# Start the Ray head process. --num-gpus should match GPUs on this node.
ray start --head --port=6379 --num-gpus=8
```

Ray will print an address like `<head-node-ip>:6379` — use it on every
other node:

```bash
# On each additional node (the worker):
ray start --address='<head-node-ip>:6379' --num-gpus=8
```

Verify the cluster sees all GPUs from any node:

```bash
ray status
# Should show total GPUs = (num_nodes * gpus_per_node), e.g. 16 for 2x8.
```

Then launch vLLM **once**, from the head node — vLLM itself schedules the
distributed workers across the Ray cluster, you do not manually start a
vLLM process per node:

```bash
vllm serve deepseek-ai/DeepSeek-V3 \
  --tensor-parallel-size 8 \
  --pipeline-parallel-size 2 \
  --distributed-executor-backend ray \
  --enable-expert-parallel \
  --gpu-memory-utilization 0.90 \
  --max-model-len 8192 \
  --trust-remote-code \
  --served-model-name deepseek-v3 \
  --host 0.0.0.0 --port 8000
```

This is the same command shape `scripts/render.py`'s `_vllm_command()`
generates from the `deepseek-v3.yaml` / `kimi-k2-instruct.yaml` presets
(including the `--distributed-executor-backend ray` and
`--enable-expert-parallel` flags, which live in each preset's `extra_args:`
list since they aren't first-class schema fields) — the container/process
running that command just needs to execute on a host that has already
`ray start`-joined the cluster described above, which is outside what a
single Compose service on one box can orchestrate today.

### 4.3 Practical notes

- **Networking**: all nodes need to reach each other on the Ray port
  (6379 by default) plus vLLM's ephemeral worker ports; put multi-node GPU
  clusters on a private/trusted network, never expose Ray's ports publicly
  (see `docs/SECURITY.md`).
- **Shared model storage**: every node needs access to the model weights.
  Either pre-pull to local disk on each node (fastest, most storage) or use
  a shared filesystem (NFS/Lustre/cloud file share) mounted at the same
  path on every node.
- **Failure domain**: losing any one node in the Ray cluster typically
  takes down the whole distributed vLLM instance (all ranks are needed for
  a forward pass). Plan restart/health-check automation accordingly — this
  is a meaningfully larger blast radius than a single-node model.
- **Start times**: loading ~700GB-1TB+ of weights across a dozen-plus GPUs
  takes much longer than the single-node presets. `render.py`'s
  `start_period_s` heuristic (`weights_gb * 3` seconds, minimum 120s) will
  compute a very long healthcheck grace period for these models — expect it
  and don't fight it by shortening timeouts.
- **When it's not worth it**: if you don't have 16x80GB-class GPUs (or
  equivalent) available, don't attempt DeepSeek-V3, Kimi-K2, or MiniMax-M1
  self-hosting at all. Use a smaller preset from this catalog (the
  R1-Distill-Qwen models are a good reasoning-model alternative at a
  fraction of the footprint) or a hosted API for the specific large model
  you need.

---

## 5. When self-hosting isn't realistic: quantized/hosted alternatives

For the largest models in this catalog — especially **Kimi-K2** (~1T
params) — even the multi-node Ray topology in §4 represents a serious
hardware commitment (16+ datacenter GPUs) that most operators simply won't
have. Rather than pretend otherwise, here's the honest fallback ladder,
cheapest/easiest to most involved:

1. **Hosted API fallback.** Use Kimi-K2 (or DeepSeek-V3, or MiniMax-M1/M2)
   via the vendor's own hosted API, or a third-party inference aggregator
   that hosts it, and reserve self-hosting for smaller models in this
   catalog that fit your actual GPU budget. LiteLLM (this stack's gateway)
   can proxy to an external OpenAI-compatible API alongside your
   self-hosted vLLM backends, so you can mix "self-hosted small models" +
   "hosted API for the one giant model" behind a single `/v1/*` endpoint —
   this is the path most operators should take for Kimi-K2 specifically.
2. **Community quantized checkpoints.** GGUF builds (for llama.cpp/Ollama)
   or INT4 quantizations of these giant MoE models can bring effective
   memory down substantially (order of 300-500GB for a ~1T-param model at
   4-bit), but still require multiple large GPUs or a large unified-memory
   host, and quality/throughput varies a lot by quantization quality —
   vet any community checkpoint carefully before production use.
3. **Full self-hosted multi-node deployment**, as documented in §4 — the
   "do it properly" option, appropriate for organizations that already
   operate multi-node GPU clusters.

This same ladder applies to MiniMax-M1/M2 and, to a lesser extent,
DeepSeek-V3 (which at least ships an official, well-supported fp8
checkpoint and has more mature multi-node vLLM support than the very newest
releases).
