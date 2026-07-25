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


def _vllm_command(model, merged: dict) -> list[str]:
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
        out.append(
            {
                "id": m.id,
                "service_name": f"vllm-{m.id}",
                "served_model_name": merged["served_model_name"],
                "task": merged.get("task", "chat"),
                "gpus": m.gpus,
                "gpu_count": len(m.gpus),
                "cuda_visible_devices": ",".join(str(i) for i in range(len(m.gpus))) or "0",
                "command": _vllm_command(m, merged),
                "start_period_s": start_period,
                "chat_template_file": merged.get("chat_template"),
                "hf_repo": merged["hf_repo"],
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


def render_all(cfg_path: Path) -> None:
    cfg = load_stack(cfg_path)
    models = build_model_contexts(cfg)
    if not models:
        print("error: no enabled models in stack.yaml — nothing to serve", file=sys.stderr)
        raise SystemExit(1)

    by_id = {m["id"]: m for m in models}
    default_model = by_id[cfg.gateway.litellm.default_model]
    embedding_model = by_id.get(cfg.gateway.litellm.embedding_model) if cfg.gateway.litellm.embedding_model else None

    ctx = {
        "cfg": cfg,
        "models": models,
        "default_model": default_model,
        "embedding_model": embedding_model,
        "ollama_models": cfg.ollama.models,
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
