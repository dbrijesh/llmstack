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
