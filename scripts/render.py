#!/usr/bin/env python3
"""
Config renderer: stack.yaml (+ configs/models/*.yaml presets) -> generated/*.

This is the ONLY place that turns declarative config into runnable artifacts.
Never edit files under generated/ by hand; re-run this script instead.

Usage:
    python scripts/render.py [path/to/stack.yaml]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema import REPO_ROOT, StackConfig, _load_preset, load_stack  # noqa: E402

GENERATED_DIR = REPO_ROOT / "generated"
TEMPLATES_DIR = REPO_ROOT / "scripts" / "templates"
GATEWAY_DIR = REPO_ROOT / "gateway"
OBS_DIR = REPO_ROOT / "observability"

# vLLM readiness is dominated by weight-loading time off disk into VRAM.
# Rough heuristic, generous on purpose: big MoE/dense checkpoints legitimately
# take minutes to load even from a warm local cache.
MIN_START_PERIOD_S = 120
SECONDS_PER_GB = 3


def _jinja_env(search_dirs: list[Path]) -> Environment:
    return Environment(
        loader=FileSystemLoader([str(d) for d in search_dirs]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def _merge_model(model, preset: dict) -> dict:
    merged = dict(preset)
    merged.update(model.overrides.model_dump(exclude_none=True))
    merged["served_model_name"] = merged.get("served_model_name") or model.id
    return merged


def _vllm_command(model, merged: dict, lora_enabled: bool = False) -> list[str]:
    args = [
        "--host", "0.0.0.0",
        "--port", "8000",
        "--model", merged["hf_repo"],
        "--served-model-name", merged["served_model_name"],
        "--tensor-parallel-size", str(merged.get("tensor_parallel_size", 1) or 1),
    ]
    pp = merged.get("pipeline_parallel_size")
    if pp and int(pp) > 1:
        args += ["--pipeline-parallel-size", str(pp)]
    if merged.get("gpu_memory_utilization") is not None:
        args += ["--gpu-memory-utilization", str(merged["gpu_memory_utilization"])]
    if merged.get("max_model_len") is not None:
        args += ["--max-model-len", str(merged["max_model_len"])]
    if merged.get("dtype"):
        args += ["--dtype", str(merged["dtype"])]
    if merged.get("quantization"):
        args += ["--quantization", str(merged["quantization"])]
    if merged.get("kv_cache_dtype") and merged["kv_cache_dtype"] != "auto":
        args += ["--kv-cache-dtype", str(merged["kv_cache_dtype"])]
    if merged.get("max_num_seqs") is not None:
        args += ["--max-num-seqs", str(merged["max_num_seqs"])]
    if merged.get("enable_prefix_caching"):
        args.append("--enable-prefix-caching")
    if merged.get("trust_remote_code"):
        args.append("--trust-remote-code")
    if merged.get("chat_template"):
        args += ["--chat-template", f"/templates/{merged['chat_template']}"]
    if merged.get("tool_call_parser"):
        args += ["--enable-auto-tool-choice", "--tool-call-parser", str(merged["tool_call_parser"])]
    if merged.get("reasoning_parser"):
        args += ["--reasoning-parser", str(merged["reasoning_parser"])]
    if merged.get("task") == "embedding":
        args += ["--runner", "pooling"]
    if lora_enabled:
        # Static bounds -- can't change at runtime, only via re-render + recreate.
        # A trained adapter with rank > 32 needs max_lora_rank raised here first
        # (mirror any change in finetune/app/schemas.py + train.py's MAX_LORA_RANK).
        #
        # max_loras=4/max_lora_rank=64 (the original values) OOM'd outright on a
        # single-GPU MoE colocation (this model + bge-m3, 44.39 GiB device): vLLM's
        # fused-MoE LoRA implementation ("MoE model detected. Using fused MoE LoRA
        # implementation.") allocates w13/w2 LoRA A/B weight-buffer tensors sized by
        # max_loras * max_lora_rank *per expert, per MoE layer* -- unlike a dense
        # model, this scales with the (large) total expert count, not just
        # hidden_size, so it dwarfs a dense model's LoRA memory footprint. Lowering
        # gpu_memory_utilization did NOT help (confirmed by live testing): this
        # allocation happens during model+LoRA loading itself, before vLLM's
        # utilization-fraction bookkeeping (which only governs the later KV-cache
        # sizing decision) is ever consulted -- identical OOM numbers
        # (42.46 GiB in use, 121.94 MiB free, tried to allocate 128 MiB) at both
        # 0.85 and 0.80. max_loras=1 (single hot adapter -- fine for a self-hosted
        # single-user setup) and max_lora_rank=32 (2x headroom over the finetune
        # UI's default training rank of 16) cuts the LoRA buffer footprint ~8x.
        # Retune further (more measure-and-adjust, gotcha #13-style) if still OOMing.
        args += [
            "--enable-lora",
            "--max-lora-rank", "32",
            "--max-loras", "1",
            "--max-cpu-loras", "2",
        ]
    for extra in merged.get("extra_args") or []:
        args.append(str(extra))
    return args


def build_model_contexts(cfg: StackConfig) -> list[dict]:
    """Precompute everything the compose/litellm/prometheus templates need per model.

    Doing the merge/derivation in Python (not Jinja) keeps the templates dumb
    and keeps this logic unit-testable.
    """
    out = []
    for m in cfg.models:
        if not m.enabled:
            continue
        preset = _load_preset(m.preset)
        merged = _merge_model(m, preset)
        weights_gb = (merged.get("vram") or {}).get("weights_gb", 20)
        start_period = max(MIN_START_PERIOD_S, int(weights_gb) * SECONDS_PER_GB)
        lora_enabled = cfg.finetune.enabled and m.id == cfg.finetune.base_model
        pricing = m.pricing.model_dump() if m.pricing else {"input_per_1m_tokens": 0.0, "output_per_1m_tokens": 0.0}
        out.append(
            {
                "id": m.id,
                "service_name": f"vllm-{m.id}",
                "served_model_name": merged["served_model_name"],
                "task": merged.get("task", "chat"),
                "gpus": m.gpus,
                "gpu_count": len(m.gpus),
                "cuda_visible_devices": ",".join(str(i) for i in range(len(m.gpus))) or "0",
                "command": _vllm_command(m, merged, lora_enabled=lora_enabled),
                "start_period_s": start_period,
                "chat_template_file": merged.get("chat_template"),
                "hf_repo": merged["hf_repo"],
                "training_hf_repo": merged.get("training_hf_repo") or merged["hf_repo"],
                "lora_enabled": lora_enabled,
                "pricing": pricing,
            }
        )
    return out


def build_external_model_contexts(cfg: StackConfig) -> list[dict]:
    """External (non-vLLM) model_list entries — currently just AWS Bedrock."""
    out = []
    for em in cfg.external_models:
        if not em.enabled:
            continue
        out.append(
            {
                "id": em.id,
                "provider": em.provider,
                "bedrock_model_id": em.bedrock_model_id,
                "region": em.region,
                "context_window": em.context_window,
                "pricing": em.pricing.model_dump(),
            }
        )
    return out


def _warn_shared_gpus(cfg: StackConfig) -> None:
    """GPU sharing is legal (two small models can coexist via
    gpu_memory_utilization fractions) but easy to get wrong, so flag it."""
    claimed: dict[int, list[str]] = {}
    for m in cfg.models:
        if not m.enabled:
            continue
        for g in m.gpus:
            claimed.setdefault(g, []).append(m.id)
    for gpu, ids in claimed.items():
        if len(ids) > 1:
            print(
                f"warning: GPU {gpu} is shared by {ids} — make sure their "
                "gpu_memory_utilization values leave room for each other "
                "(they are independent vLLM processes, not aware of one another)",
                file=sys.stderr,
            )


def _finetune_pause_model_ids(cfg: StackConfig, models_by_id: dict) -> list[str]:
    """Which enabled model ids a fine-tuning run must stop before it starts.

    Explicit finetune.pause_models wins; otherwise auto-derive every enabled
    model sharing a GPU with finetune.gpus (the base model itself included,
    since its own inference container has to stop too before training can
    use that GPU, then gets hot-reloaded with the new adapter afterward).
    """
    if not cfg.finetune.enabled:
        return []
    if cfg.finetune.pause_models:
        return [mid for mid in cfg.finetune.pause_models if mid in models_by_id]
    gpu_set = set(cfg.finetune.gpus)
    return [mid for mid, m in models_by_id.items() if gpu_set & set(m["gpus"])]


def render_all(cfg_path: Path) -> None:
    cfg = load_stack(cfg_path)
    models = build_model_contexts(cfg)
    if not models:
        print("error: no enabled models in stack.yaml — nothing to serve", file=sys.stderr)
        raise SystemExit(1)

    by_id = {m["id"]: m for m in models}
    default_model = by_id[cfg.gateway.litellm.default_model]
    embedding_model = by_id.get(cfg.gateway.litellm.embedding_model) if cfg.gateway.litellm.embedding_model else None

    external_models = build_external_model_contexts(cfg)
    ext_by_id = {m["id"]: m for m in external_models}
    frontier_fallback_model = (
        ext_by_id.get(cfg.gateway.litellm.frontier_fallback_model)
        if cfg.gateway.litellm.frontier_fallback_model
        else None
    )

    finetune_base_model = by_id.get(cfg.finetune.base_model) if cfg.finetune.enabled else None
    finetune_pause_ids = _finetune_pause_model_ids(cfg, by_id)
    finetune_pause_containers = [
        f"{cfg.stack.name}-{by_id[mid]['service_name']}" for mid in finetune_pause_ids
    ]
    # device_ids scopes the finetune container to these physical GPUs, but
    # like every other service in this stack, CUDA renumbers them from 0
    # inside the container (see build_model_contexts' cuda_visible_devices) --
    # gpu_control/gpu_wait.py and training/train.py's device_map both need
    # the *local* indices, not the host ones.
    finetune_local_gpu_indices = list(range(len(cfg.finetune.gpus)))

    ctx = {
        "cfg": cfg,
        "models": models,
        "default_model": default_model,
        "embedding_model": embedding_model,
        "ollama_models": cfg.ollama.models,
        "external_models": external_models,
        "frontier_fallback_model": frontier_fallback_model,
        "finetune_base_model": finetune_base_model,
        "finetune_pause_containers": finetune_pause_containers,
        "finetune_local_gpu_indices": finetune_local_gpu_indices,
    }

    _warn_shared_gpus(cfg)

    GENERATED_DIR.mkdir(exist_ok=True)

    # docker-compose.yaml
    env = _jinja_env([TEMPLATES_DIR])
    tpl = env.get_template("docker-compose.yaml.j2")
    _write(GENERATED_DIR / "docker-compose.yaml", tpl.render(**ctx))

    # litellm-config.yaml
    env = _jinja_env([GATEWAY_DIR / "litellm"])
    tpl = env.get_template("litellm-config.yaml.j2")
    _write(GENERATED_DIR / "litellm-config.yaml", tpl.render(**ctx))

    # nginx.conf
    env = _jinja_env([GATEWAY_DIR / "nginx"])
    tpl = env.get_template("nginx.conf.j2")
    _write(GENERATED_DIR / "nginx.conf", tpl.render(**ctx))

    # prometheus.yml
    env = _jinja_env([OBS_DIR / "prometheus"])
    tpl = env.get_template("prometheus.yml.j2")
    _write(GENERATED_DIR / "prometheus.yml", tpl.render(**ctx))

    # alert.rules.yml (always rendered; only wired into Prometheus/Alertmanager if enabled)
    tpl = env.get_template("alert.rules.yml.j2")
    _write(GENERATED_DIR / "alert.rules.yml", tpl.render(**ctx))

    print(f"OK: rendered {len(models)} model service(s) -> {GENERATED_DIR}")
    for m in models:
        print(f"  - {m['service_name']}  ({m['hf_repo']}, GPUs {m['gpus'] or '[]'}, "
              f"start_period={m['start_period_s']}s)")


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")
    print(f"  wrote {path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    render_all(Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT / "stack.yaml")
