"""
render.py tests: given a valid stack.yaml, the generated artifacts must be
internally consistent (right service names, GPU device_ids, profile
labels, no unrendered Jinja, valid YAML/JSON where applicable).

render_all() always writes into the real repo's generated/ directory (see
schema.REPO_ROOT) rather than an injectable path — these tests accept that
and inspect the real generated/ files after calling it. The session-scoped
autouse fixture in conftest.py re-renders the real stack.yaml once the
whole suite finishes, so a normal `./llmstack render` afterwards is a no-op.
"""
import yaml
import render
from conftest import write_stack


def _env_dict(svc: dict) -> dict:
    """docker-compose.yaml.j2 emits environment as a `- KEY=VALUE` list."""
    return dict(item.split("=", 1) for item in svc["environment"])


def test_render_all_writes_expected_files(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    gen = render.GENERATED_DIR
    for name in ("docker-compose.yaml", "litellm-config.yaml", "nginx.conf",
                 "prometheus.yml", "alert.rules.yml"):
        assert (gen / name).is_file(), f"missing {name}"


def test_compose_output_is_valid_yaml_with_expected_service(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    assert "vllm-chat" in compose["services"]
    svc = compose["services"]["vllm-chat"]
    assert "inference" in svc["profiles"]
    # GPU 0 requested on the host -> renumbered to local index 0 inside the container
    assert _env_dict(svc)["CUDA_VISIBLE_DEVICES"] == "0"
    devices = svc["deploy"]["resources"]["reservations"]["devices"]
    assert devices[0]["device_ids"] == ["0"]
    assert devices[0]["capabilities"] == ["gpu"]


def test_compose_only_nginx_exposes_host_ports(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    for name, svc in compose["services"].items():
        if name == "nginx":
            assert svc.get("ports"), "nginx must publish host ports"
        else:
            assert not svc.get("ports"), f"{name} must not publish host ports (see docs/SECURITY.md)"


def test_litellm_config_lists_enabled_models(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    cfg = yaml.safe_load((render.GENERATED_DIR / "litellm-config.yaml").read_text())
    names = {m["model_name"] for m in cfg["model_list"]}
    assert "chat" in names
    assert cfg["general_settings"]["master_key"] == "os.environ/LITELLM_MASTER_KEY"
    assert "prometheus" in cfg["litellm_settings"]["callbacks"]


def test_nginx_conf_has_no_unrendered_jinja(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    text = (render.GENERATED_DIR / "nginx.conf").read_text()
    assert "{%" not in text and "{{" not in text
    assert "listen 443 ssl" in text
    assert "proxy_buffering off" in text


def test_prometheus_yml_scrapes_every_enabled_model(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    cfg = yaml.safe_load((render.GENERATED_DIR / "prometheus.yml").read_text())
    job_names = {j["job_name"] for j in cfg["scrape_configs"]}
    assert "vllm-chat" in job_names


def test_render_rejects_config_with_no_enabled_models(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: false, gpus: [0]}
gateway: {litellm: {default_model: chat}}
""")
    # schema.load_stack itself already rejects an unenabled default_model,
    # so render_all must fail via schema validation before reaching its
    # own "no enabled models" guard.
    import pytest
    with pytest.raises(SystemExit):
        render.render_all(p)


def test_multi_gpu_model_renumbers_cuda_visible_devices(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
hardware: {gpus: 2}
models:
  - id: big
    preset: qwen/qwen3-32b
    enabled: true
    gpus: [0, 1]
    overrides: {max_model_len: 8192}
gateway: {litellm: {default_model: big}}
""")
    render.render_all(p)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    svc = compose["services"]["vllm-big"]
    # Host GPU indices [0, 1] -> container always sees itself as GPU 0,1
    # (device_ids scopes which host GPUs, CUDA renumbers from 0 inside).
    assert _env_dict(svc)["CUDA_VISIBLE_DEVICES"] == "0,1"
    devices = svc["deploy"]["resources"]["reservations"]["devices"]
    assert devices[0]["device_ids"] == ["0", "1"]
    assert "--tensor-parallel-size" in svc["command"]


def test_external_models_disabled_by_default_no_bedrock_entry(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    cfg = yaml.safe_load((render.GENERATED_DIR / "litellm-config.yaml").read_text())
    assert not any(m["litellm_params"]["model"].startswith("bedrock/") for m in cfg["model_list"])
    assert "context_window_fallbacks" not in cfg["litellm_settings"]
    assert "fallbacks" not in cfg["litellm_settings"]
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    assert "AWS_ACCESS_KEY_ID" not in _env_dict(compose["services"]["litellm"])


def test_external_model_enabled_with_fallback_renders_bedrock_and_fallback_blocks(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
  - {id: emb, preset: baai/bge-m3, enabled: true, gpus: [0]}
external_models:
  - id: sonnet
    enabled: true
    bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0
    region: us-west-2
    pricing: {input_per_1m_tokens: 3.0, output_per_1m_tokens: 15.0}
gateway:
  litellm: {default_model: chat, embedding_model: emb, frontier_fallback_model: sonnet}
""")
    render.render_all(p)
    cfg = yaml.safe_load((render.GENERATED_DIR / "litellm-config.yaml").read_text())
    bedrock_entries = [m for m in cfg["model_list"] if m["litellm_params"]["model"].startswith("bedrock/")]
    assert len(bedrock_entries) == 1
    entry = bedrock_entries[0]
    assert entry["model_name"] == "sonnet"
    assert entry["litellm_params"]["model"] == "bedrock/anthropic.claude-sonnet-4-5-20250929-v1:0"
    assert entry["litellm_params"]["aws_region_name"] == "us-west-2"
    assert entry["model_info"]["input_cost_per_token"] == 3.0 / 1_000_000
    # chat (non-embedding) model gets fallback routing to the frontier model,
    # the embedding model does not (nonsensical to fall an embedding request
    # back to a chat-only frontier model).
    assert {"chat": ["sonnet"]} in cfg["litellm_settings"]["context_window_fallbacks"]
    assert {"chat": ["sonnet"]} in cfg["litellm_settings"]["fallbacks"]
    assert not any("emb" in d for d in cfg["litellm_settings"]["fallbacks"])

    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    litellm_env = _env_dict(compose["services"]["litellm"])
    assert litellm_env["AWS_ACCESS_KEY_ID"] == "${AWS_ACCESS_KEY_ID}"


def test_external_model_with_instance_role_omits_aws_static_keys(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
external_models:
  - id: sonnet
    enabled: true
    bedrock_model_id: anthropic.claude-sonnet-4-5-20250929-v1:0
    pricing: {input_per_1m_tokens: 3.0, output_per_1m_tokens: 15.0}
gateway:
  litellm: {default_model: chat, frontier_fallback_model: sonnet, aws_credentials_mode: instance_role}
""")
    render.render_all(p)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    litellm_env = _env_dict(compose["services"]["litellm"])
    # Static keys must be entirely absent (not present-as-empty-string) so
    # boto3 falls through to the instance metadata / attached IAM role.
    assert "AWS_ACCESS_KEY_ID" not in litellm_env
    assert "AWS_SECRET_ACCESS_KEY" not in litellm_env


def test_finetune_disabled_renders_no_finetune_service(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    assert "finetune" not in compose["services"]
    text = (render.GENERATED_DIR / "nginx.conf").read_text()
    assert "location /finetune/" not in text


def test_finetune_enabled_renders_service_and_lora_flags(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
finetune: {enabled: true, base_model: chat, gpus: [0]}
""")
    render.render_all(p)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())

    assert "finetune" in compose["services"]
    ft = compose["services"]["finetune"]
    assert ft["profiles"] == ["finetune"]
    assert not ft.get("ports"), "finetune must not publish host ports (see docs/SECURITY.md)"

    chat = compose["services"]["vllm-chat"]
    assert "--enable-lora" in chat["command"]
    assert "--max-lora-rank" in chat["command"]
    assert _env_dict(chat)["VLLM_ALLOW_RUNTIME_LORA_UPDATING"] == "1"

    # qwen3-4b-instruct's preset has no training_hf_repo override -> finetune
    # trains against the same repo the model serves from.
    assert _env_dict(ft)["BASE_MODEL_HF_REPO"] == "Qwen/Qwen3-4B-Instruct-2507"

    text = (render.GENERATED_DIR / "nginx.conf").read_text()
    assert "location /finetune/" in text
    assert "{%" not in text and "{{" not in text


def test_finetune_uses_training_hf_repo_override_when_serving_repo_is_prequantized(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: coder, preset: qwen/qwen3-coder-30b-a3b-instruct-fp8, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: coder}}
finetune: {enabled: true, base_model: coder, gpus: [0]}
""")
    render.render_all(p)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())

    # The vLLM container still serves the FP8-quantized checkpoint...
    coder = compose["services"]["vllm-coder"]
    assert "Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8" in coder["command"]

    # ...but finetune trains QLoRA against the unquantized bf16 repo, since
    # bitsandbytes can't re-quantize an already FP8-block-quantized checkpoint.
    ft_env = _env_dict(compose["services"]["finetune"])
    assert ft_env["BASE_MODEL_HF_REPO"] == "Qwen/Qwen3-Coder-30B-A3B-Instruct"


def test_console_disabled_renders_no_console_service(minimal_stack_yaml):
    render.render_all(minimal_stack_yaml)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())
    assert "console" not in compose["services"]
    text = (render.GENERATED_DIR / "nginx.conf").read_text()
    assert "location /console/" not in text


def test_console_enabled_renders_service_and_nginx_location(tmp_path):
    p = write_stack(tmp_path, """
stack: {name: t, domain: t.example.com}
models:
  - {id: chat, preset: qwen/qwen3-4b-instruct, enabled: true, gpus: [0]}
gateway: {litellm: {default_model: chat}}
console: {enabled: true, refresh_interval_s: 10}
""")
    render.render_all(p)
    compose = yaml.safe_load((render.GENERATED_DIR / "docker-compose.yaml").read_text())

    assert "console" in compose["services"]
    console = compose["services"]["console"]
    assert console["profiles"] == ["console"]
    assert not console.get("ports"), "console must not publish host ports (see docs/SECURITY.md)"
    env = _env_dict(console)
    assert env["REFRESH_INTERVAL_S"] == "10"
    assert env["LITELLM_MASTER_KEY"] == "${LITELLM_MASTER_KEY}"
    assert console["depends_on"]["litellm"]["condition"] == "service_healthy"
    assert console["depends_on"]["prometheus"]["condition"] == "service_healthy"

    text = (render.GENERATED_DIR / "nginx.conf").read_text()
    assert "location /console/" in text
    assert "{%" not in text and "{{" not in text
