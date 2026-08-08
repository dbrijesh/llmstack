"""
Validation-engine tests. Each test exercises one cross-field rule in
scripts/schema.py by writing a minimal stack.yaml variant and asserting it
either loads cleanly or raises SystemExit (schema.load_stack's contract:
prints a message and exits rather than letting ValidationError escape).
"""
from pathlib import Path

import pytest
import schema
from conftest import write_stack


def test_minimal_stack_is_valid(minimal_stack_yaml):
    cfg = schema.load_stack(minimal_stack_yaml)
    assert len(cfg.models) == 1
    assert cfg.models[0].id == "chat"
    assert cfg.gateway.litellm.default_model == "chat"


def test_default_stack_yaml_is_valid():
    """The shipped stack.yaml at repo root must always validate — it's the
    example every doc points at."""
    cfg = schema.load_stack(schema.REPO_ROOT / "stack.yaml")
    assert any(m.enabled for m in cfg.models)


def test_duplicate_model_ids_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
  - {id: chat, preset: baai/bge-m3, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_unknown_preset_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: nobody/nothing, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_default_model_must_be_enabled(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: false, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_embedding_model_must_be_enabled(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
  - {id: emb, preset: baai/bge-m3, enabled: false, gpus: [0]}
gateway: {litellm: {default_model: chat, embedding_model: emb}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_gpu_index_beyond_hardware_count_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
hardware: {gpus: 1}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [3]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_duplicate_gpu_within_one_model_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0, 0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_shared_gpu_across_models_is_allowed(tmp_path):
    """Two models sharing a GPU index is legal (independent vLLM processes,
    operator manages gpu_memory_utilization headroom manually) — only a
    render.py warning, never a hard schema error."""
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
  - {id: emb, preset: baai/bge-m3, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat, embedding_model: emb}}
""")
    cfg = schema.load_stack(p)
    assert len(cfg.models) == 2


def test_tls_letsencrypt_requires_email(tmp_path):
    p = write_stack(tmp_path, """
stack:
  name: t
  domain: t.example.com
  tls: {mode: letsencrypt}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_tls_byo_requires_cert_and_key_paths(tmp_path):
    p = write_stack(tmp_path, """
stack:
  name: t
  domain: t.example.com
  tls: {mode: byo}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_http_and_https_port_must_differ(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com, http_port: 8443, https_port: 8443}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_reserved_ssh_port_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com, http_port: 22}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_ollama_enabled_requires_models(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
ollama: {enabled: true, models: []}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_vram_overcommit_on_single_gpu_rejected(tmp_path):
    """qwen3-32b's weights alone (~65GB bf16) exceed a declared 24GB GPU."""
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
hardware: {gpus: 1, gpu_memory_gb: 24}
models:
  - {id: big, preset: qwen/qwen3-32b, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: big}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_vram_check_skipped_when_gpu_memory_gb_unset(tmp_path):
    """Same oversized model, but hardware.gpu_memory_gb is null (default) ->
    the check is opt-in and must not fire."""
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
hardware: {gpus: 1}
models:
  - {id: big, preset: qwen/qwen3-32b, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: big}}
""")
    cfg = schema.load_stack(p)
    assert cfg.models[0].id == "big"


def test_invalid_model_id_casing_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: Chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: Chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_gpu_memory_utilization_out_of_range_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - id: chat
    preset: qwen/qwen3-4b-instruct
    enabled: true
    gpus: [0]
    overrides: {gpu_memory_utilization: 1.5}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_missing_config_file_exits(tmp_path):
    with pytest.raises(SystemExit):
        schema.load_stack(tmp_path / "does-not-exist.yaml")


def test_finetune_disabled_by_default(minimal_stack_yaml):
    cfg = schema.load_stack(minimal_stack_yaml)
    assert cfg.finetune.enabled is False


def test_console_disabled_by_default(minimal_stack_yaml):
    cfg = schema.load_stack(minimal_stack_yaml)
    assert cfg.console.enabled is False
    assert cfg.console.refresh_interval_s == 5


def test_console_zero_refresh_interval_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
console: {enabled: true, refresh_interval_s: 0}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_finetune_requires_enabled_base_model(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: false, gpus: [0]}
  - {id: other, preset: baai/bge-m3, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: other}}
finetune: {enabled: true, base_model: chat, gpus: [0]}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_finetune_valid_base_model_accepted(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
finetune: {enabled: true, base_model: chat, gpus: [0]}
""")
    cfg = schema.load_stack(p)
    assert cfg.finetune.base_model == "chat"


def test_finetune_unknown_pause_model_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
finetune: {enabled: true, base_model: chat, gpus: [0], pause_models: [nobody]}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_finetune_gpu_index_beyond_hardware_count_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
hardware: {gpus: 1}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
finetune: {enabled: true, base_model: chat, gpus: [3]}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_external_models_disabled_by_default_is_valid(minimal_stack_yaml):
    cfg = schema.load_stack(minimal_stack_yaml)
    assert cfg.external_models == []
    assert cfg.gateway.litellm.frontier_fallback_model is None


def test_external_model_duplicate_ids_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
external_models:
  - {id: sonnet, enabled: false, bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0}
  - {id: sonnet, enabled: false, bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_external_model_id_collision_with_local_model_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: sonnet, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
external_models:
  - {id: sonnet, enabled: false, bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0}
gateway: {litellm: {default_model: sonnet}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_frontier_fallback_model_must_be_enabled_external_model(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
external_models:
  - {id: sonnet, enabled: false, bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0}
gateway: {litellm: {default_model: chat, frontier_fallback_model: sonnet}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_frontier_fallback_model_valid_when_external_model_enabled(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
external_models:
  - {id: sonnet, enabled: true, bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0}
gateway: {litellm: {default_model: chat, frontier_fallback_model: sonnet}}
""")
    cfg = schema.load_stack(p)
    assert cfg.gateway.litellm.frontier_fallback_model == "sonnet"
    assert cfg.external_models[0].pricing.input_per_1m_tokens == 0.0


def test_external_model_id_casing_rejected(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
external_models:
  - {id: Sonnet, enabled: false, bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0}
gateway: {litellm: {default_model: chat}}
""")
    with pytest.raises(SystemExit):
        schema.load_stack(p)


def test_finetune_disabled_skips_base_model_validation(tmp_path):
    """finetune.base_model can be garbage/unset while finetune.enabled is
    false -- the section is simply inert until turned on."""
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
finetune: {enabled: false, base_model: does-not-exist}
""")
    cfg = schema.load_stack(p)
    assert cfg.finetune.enabled is False
