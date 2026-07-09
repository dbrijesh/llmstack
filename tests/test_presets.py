"""
Catalog-wide sanity checks over every configs/models/**/*.yaml preset —
independent of any specific stack.yaml. Catches typos/missing fields in
new presets (e.g. from docs/SIZING.md additions) without needing to wire
each one into stack.yaml first.
"""
import yaml
import schema

REQUIRED_KEYS = {
    "family", "display_name", "hf_repo", "task", "dtype",
    "tensor_parallel_size", "gpu_memory_utilization", "max_model_len",
    "vram", "min_gpus",
}


def _all_presets():
    return sorted(schema.MODELS_DIR.rglob("*.yaml"))


def test_at_least_one_preset_exists():
    assert _all_presets(), f"no presets found under {schema.MODELS_DIR}"


def test_every_preset_is_valid_yaml_and_has_required_keys():
    problems = []
    for path in _all_presets():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        missing = REQUIRED_KEYS - data.keys()
        if missing:
            problems.append(f"{path.relative_to(schema.MODELS_DIR)}: missing {sorted(missing)}")
    assert not problems, "\n".join(problems)


def test_every_preset_task_is_chat_or_embedding():
    bad = []
    for path in _all_presets():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("task") not in ("chat", "embedding"):
            bad.append(str(path.relative_to(schema.MODELS_DIR)))
    assert not bad, f"presets with invalid task: {bad}"


def test_every_preset_vram_weights_gb_is_positive_number():
    bad = []
    for path in _all_presets():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        weights_gb = (data.get("vram") or {}).get("weights_gb")
        if not isinstance(weights_gb, (int, float)) or weights_gb <= 0:
            bad.append(str(path.relative_to(schema.MODELS_DIR)))
    assert not bad, f"presets with missing/invalid vram.weights_gb: {bad}"


def test_every_preset_gpu_memory_utilization_in_range():
    bad = []
    for path in _all_presets():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        gmu = data.get("gpu_memory_utilization")
        if gmu is not None and not (0.0 < gmu <= 1.0):
            bad.append(str(path.relative_to(schema.MODELS_DIR)))
    assert not bad, f"presets with out-of-range gpu_memory_utilization: {bad}"


def test_preset_file_path_matches_org_model_id_convention():
    """configs/models/<org>/<model-id>.yaml — this is the exact string a
    stack.yaml `preset:` field must match (schema._presets_exist), so a
    misplaced file silently becomes unreachable rather than erroring."""
    bad = []
    for path in _all_presets():
        rel = path.relative_to(schema.MODELS_DIR)
        if len(rel.parts) != 2:
            bad.append(str(rel))
    assert not bad, f"presets not in <org>/<model-id>.yaml form: {bad}"


def test_sample_stack_yaml_presets_are_a_subset_of_the_catalog():
    available = {str(p.relative_to(schema.MODELS_DIR))[: -len(".yaml")].replace("\\", "/")
                 for p in _all_presets()}
    cfg = schema.load_stack(schema.REPO_ROOT / "stack.yaml")
    for m in cfg.models:
        assert m.preset in available, f"stack.yaml references unknown preset {m.preset}"
