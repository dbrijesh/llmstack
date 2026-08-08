"""
Pydantic schema + cross-field validation for stack.yaml.

This is the single place that knows what a valid stack.yaml looks like.
render.py imports load_stack() and trusts the result completely — no
further validation happens downstream. Fail fast, fail loud, with
actionable messages (they're shown to the operator verbatim).
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Literal, Optional, Union

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

REPO_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = REPO_ROOT / "configs" / "models"

# Ports the stack itself binds on the host. Everything else (LiteLLM,
# Postgres, Redis, Grafana, vLLM, ...) is internal-network-only — see
# docs/SECURITY.md. Kept here so render.py and validation agree on what
# "reserved" means.
RESERVED_HOST_PORTS = {22}


class TlsConfig(BaseModel):
    mode: Literal["self-signed", "letsencrypt", "byo", "off"] = "self-signed"
    email: Optional[str] = None
    cert_path: Optional[str] = None
    key_path: Optional[str] = None

    @model_validator(mode="after")
    def _check_mode_requirements(self) -> "TlsConfig":
        if self.mode == "letsencrypt" and not self.email:
            raise ValueError("stack.tls.mode is 'letsencrypt' but stack.tls.email is not set")
        if self.mode == "byo" and (not self.cert_path or not self.key_path):
            raise ValueError(
                "stack.tls.mode is 'byo' but cert_path/key_path are not both set"
            )
        return self


class StackMeta(BaseModel):
    name: str = "llm-stack"
    domain: str = "llm.internal.example.com"
    tls: TlsConfig = Field(default_factory=TlsConfig)
    http_port: int = 80
    https_port: int = 443

    @field_validator("name")
    @classmethod
    def _name_is_dns_safe(cls, v: str) -> str:
        if not v or not all(c.isalnum() or c in "-_" for c in v):
            raise ValueError(f"stack.name '{v}' must be alphanumeric/dash/underscore only")
        return v


class HardwareConfig(BaseModel):
    gpus: Union[Literal["auto"], int] = "auto"
    gpu_memory_gb: Optional[int] = None

    @field_validator("gpus")
    @classmethod
    def _gpus_positive(cls, v):
        if isinstance(v, int) and v < 0:
            raise ValueError("hardware.gpus must be >= 0 or 'auto'")
        return v


class ModelOverrides(BaseModel):
    model_config = {"extra": "forbid"}

    tensor_parallel_size: Optional[int] = None
    pipeline_parallel_size: Optional[int] = None
    gpu_memory_utilization: Optional[float] = None
    max_model_len: Optional[int] = None
    dtype: Optional[str] = None
    quantization: Optional[str] = None
    kv_cache_dtype: Optional[str] = None
    enable_prefix_caching: Optional[bool] = None
    max_num_seqs: Optional[int] = None
    served_model_name: Optional[str] = None
    chat_template: Optional[str] = None
    trust_remote_code: Optional[bool] = None
    tool_call_parser: Optional[str] = None
    reasoning_parser: Optional[str] = None
    extra_args: Optional[list[str]] = None

    @field_validator("gpu_memory_utilization")
    @classmethod
    def _fraction(cls, v):
        if v is not None and not (0.0 < v <= 1.0):
            raise ValueError("gpu_memory_utilization must be in (0.0, 1.0]")
        return v


class ExternalModelPricing(BaseModel):
    input_per_1m_tokens: float = 0.0
    output_per_1m_tokens: float = 0.0

    @field_validator("input_per_1m_tokens", "output_per_1m_tokens")
    @classmethod
    def _non_negative(cls, v: float) -> float:
        if v < 0:
            raise ValueError("pricing values must be >= 0")
        return v


class ModelEntry(BaseModel):
    id: str
    preset: str
    enabled: bool = True
    gpus: list[int] = Field(default_factory=list)
    overrides: ModelOverrides = Field(default_factory=ModelOverrides)
    pricing: Optional[ExternalModelPricing] = None

    @field_validator("id")
    @classmethod
    def _id_is_dns_safe(cls, v: str) -> str:
        if not v or not all(c.isalnum() or c in "-" for c in v) or v != v.lower():
            raise ValueError(
                f"models[].id '{v}' must be lowercase alphanumeric/dash only "
                "(it becomes a container name and a served_model_name default)"
            )
        return v

    @field_validator("gpus")
    @classmethod
    def _gpus_non_negative(cls, v: list[int]) -> list[int]:
        if any(g < 0 for g in v):
            raise ValueError("models[].gpus entries must be >= 0")
        if len(v) != len(set(v)):
            raise ValueError("models[].gpus contains duplicate GPU indices")
        return v


class ExternalModelEntry(BaseModel):
    id: str
    enabled: bool = False
    provider: Literal["bedrock"] = "bedrock"
    bedrock_model_id: str
    region: str = "us-east-1"
    context_window: int = 200000
    pricing: ExternalModelPricing = Field(default_factory=ExternalModelPricing)

    @field_validator("id")
    @classmethod
    def _id_is_dns_safe(cls, v: str) -> str:
        if not v or not all(c.isalnum() or c in "-" for c in v) or v != v.lower():
            raise ValueError(
                f"external_models[].id '{v}' must be lowercase alphanumeric/dash only "
                "(it becomes the LiteLLM model_name)"
            )
        return v


class GatewayLitellm(BaseModel):
    budgets_enabled: bool = True
    cache: bool = True
    default_model: str
    embedding_model: Optional[str] = None
    frontier_fallback_model: Optional[str] = None   # id of an enabled external_models[] entry
    # "env" (default): litellm reads AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY from
    # .env via docker-compose interpolation. "instance_role": those two env vars
    # are omitted entirely so boto3 falls through to the EC2 instance metadata
    # service / attached IAM role instead -- setting them to an EMPTY string
    # (which docker-compose does if .env doesn't define them) makes botocore's
    # environment credential provider "find" empty credentials and stop there,
    # never reaching the instance-role fallback, so the two must be left unset
    # rather than set-to-empty for this mode to work.
    aws_credentials_mode: Literal["env", "instance_role"] = "env"


class RateLimits(BaseModel):
    default_rpm: int = 60
    default_tpm: int = 200000


class GatewayConfig(BaseModel):
    litellm: GatewayLitellm
    rate_limits: RateLimits = Field(default_factory=RateLimits)


class ObservabilityConfig(BaseModel):
    grafana: bool = True
    alertmanager: bool = False
    loki: bool = False
    alert_webhook_url: Optional[str] = None


class OpenWebUIConfig(BaseModel):
    enabled: bool = True
    signup: bool = False
    postgres_backed: bool = False


class UIConfig(BaseModel):
    open_webui: OpenWebUIConfig = Field(default_factory=OpenWebUIConfig)


class OllamaConfig(BaseModel):
    enabled: bool = False
    models: list[str] = Field(default_factory=list)


class FinetuneStorage(BaseModel):
    datasets_dir: str = "./data/finetune/datasets"
    checkpoints_dir: str = "./data/finetune/checkpoints"
    adapters_dir: str = "./data/finetune/adapters"


class FinetuneLimits(BaseModel):
    max_concurrent_jobs: int = 1
    max_upload_mb: int = 200


class FinetuneAutoDeploy(BaseModel):
    enabled: bool = True
    litellm_model_prefix: str = "ft-"


class FinetuneConfig(BaseModel):
    enabled: bool = False
    base_model: Optional[str] = None          # must be the id of an enabled model
    gpus: list[int] = Field(default_factory=list)
    pause_models: list[str] = Field(default_factory=list)   # empty = auto-derive
                                                              # (every enabled model
                                                              # sharing a GPU with
                                                              # finetune.gpus)
    hf_token_env: str = "HF_TOKEN"            # fallback token; UI can override per-run
    storage: FinetuneStorage = Field(default_factory=FinetuneStorage)
    limits: FinetuneLimits = Field(default_factory=FinetuneLimits)
    auto_deploy: FinetuneAutoDeploy = Field(default_factory=FinetuneAutoDeploy)

    @field_validator("gpus")
    @classmethod
    def _gpus_non_negative(cls, v: list[int]) -> list[int]:
        if any(g < 0 for g in v):
            raise ValueError("finetune.gpus entries must be >= 0")
        return v


class ConsoleConfig(BaseModel):
    enabled: bool = False
    refresh_interval_s: int = 5

    @field_validator("refresh_interval_s")
    @classmethod
    def _refresh_interval_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("console.refresh_interval_s must be >= 1")
        return v


class CloudConfig(BaseModel):
    instance_type: Optional[str] = None   # provider-specific SKU/instance type; null = script picks a default
    gpu_count: int = 1
    region: Optional[str] = None
    disk_size_gb: int = 200


class DeploymentConfig(BaseModel):
    target: Literal["docker-compose", "azure", "aws", "runpod", "vastai", "onprem"] = (
        "docker-compose"
    )
    cloud: CloudConfig = Field(default_factory=CloudConfig)


class SecurityConfig(BaseModel):
    ip_allowlist: list[str] = Field(default_factory=list)   # empty = allow all
    grafana_basic_auth: bool = False
    edge_rate_limit_rps: int = 10


class StackConfig(BaseModel):
    stack: StackMeta = Field(default_factory=StackMeta)
    hardware: HardwareConfig = Field(default_factory=HardwareConfig)
    models: list[ModelEntry] = Field(default_factory=list)
    external_models: list[ExternalModelEntry] = Field(default_factory=list)
    gateway: GatewayConfig
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    ui: UIConfig = Field(default_factory=UIConfig)
    ollama: OllamaConfig = Field(default_factory=OllamaConfig)
    finetune: FinetuneConfig = Field(default_factory=FinetuneConfig)
    console: ConsoleConfig = Field(default_factory=ConsoleConfig)
    deployment: DeploymentConfig = Field(default_factory=DeploymentConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)

    # Populated by _load_presets() after schema validation, keyed by model id.
    _presets: dict = {}

    # -- cross-field validation ------------------------------------------------

    @model_validator(mode="after")
    def _unique_model_ids(self) -> "StackConfig":
        ids = [m.id for m in self.models]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"models[].id must be unique, duplicated: {sorted(dupes)}")
        return self

    @model_validator(mode="after")
    def _unique_external_model_ids(self) -> "StackConfig":
        ids = [m.id for m in self.external_models]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"external_models[].id must be unique, duplicated: {sorted(dupes)}")
        local_ids = {m.id for m in self.models}
        collisions = local_ids & set(ids)
        if collisions:
            raise ValueError(
                f"external_models[].id collides with models[].id: {sorted(collisions)}"
            )
        return self

    @model_validator(mode="after")
    def _frontier_fallback_model_is_enabled(self) -> "StackConfig":
        ffm = self.gateway.litellm.frontier_fallback_model
        if ffm is None:
            return self
        enabled_ids = {m.id for m in self.external_models if m.enabled}
        if ffm not in enabled_ids:
            raise ValueError(
                f"gateway.litellm.frontier_fallback_model '{ffm}' must be the id of an "
                f"ENABLED external_models[] entry. Enabled external models: "
                f"{sorted(enabled_ids) or '(none)'}"
            )
        return self

    @model_validator(mode="after")
    def _presets_exist(self) -> "StackConfig":
        missing = []
        for m in self.models:
            preset_path = MODELS_DIR / f"{m.preset}.yaml"
            if not preset_path.is_file():
                missing.append(f"models[id={m.id}].preset '{m.preset}' -> {preset_path} not found")
        if missing:
            raise ValueError(
                "Unknown model preset(s):\n  " + "\n  ".join(missing) +
                f"\nAvailable presets: {sorted(_available_presets())}"
            )
        return self

    @model_validator(mode="after")
    def _default_model_is_enabled(self) -> "StackConfig":
        enabled_ids = {m.id for m in self.models if m.enabled}
        dm = self.gateway.litellm.default_model
        if dm not in enabled_ids:
            raise ValueError(
                f"gateway.litellm.default_model '{dm}' must be the id of an ENABLED model. "
                f"Enabled models: {sorted(enabled_ids) or '(none)'}"
            )
        em = self.gateway.litellm.embedding_model
        if em is not None and em not in enabled_ids:
            raise ValueError(
                f"gateway.litellm.embedding_model '{em}' must be the id of an ENABLED model. "
                f"Enabled models: {sorted(enabled_ids) or '(none)'}"
            )
        return self

    @model_validator(mode="after")
    def _gpu_indices_within_hardware(self) -> "StackConfig":
        if isinstance(self.hardware.gpus, int):
            max_allowed = self.hardware.gpus
            for m in self.models:
                if not m.enabled:
                    continue
                for g in m.gpus:
                    if g >= max_allowed:
                        raise ValueError(
                            f"models[id={m.id}] requests GPU index {g} but "
                            f"hardware.gpus={max_allowed} (valid indices: 0..{max_allowed - 1})"
                        )
        return self

    @model_validator(mode="after")
    def _vram_budget(self) -> "StackConfig":
        if self.hardware.gpu_memory_gb is None:
            return self  # opt-in check; skip if operator hasn't told us GPU size
        per_gpu_committed: dict[int, float] = {}
        for m in self.models:
            if not m.enabled:
                continue
            preset = _load_preset(m.preset)
            vram = preset.get("vram", {})
            weights_gb = vram.get("weights_gb")
            if weights_gb is None or not m.gpus:
                continue
            per_gpu_share = weights_gb / len(m.gpus)
            for g in m.gpus:
                per_gpu_committed[g] = per_gpu_committed.get(g, 0.0) + per_gpu_share
        overcommitted = {
            g: gb for g, gb in per_gpu_committed.items() if gb > self.hardware.gpu_memory_gb
        }
        if overcommitted:
            details = ", ".join(f"GPU {g}: {gb:.1f}GB committed" for g, gb in overcommitted.items())
            raise ValueError(
                f"Model weights alone exceed hardware.gpu_memory_gb={self.hardware.gpu_memory_gb}: "
                f"{details}. This does not even count KV cache. Lower gpu_memory_utilization, "
                "pick a quantized preset, add more GPUs to tensor_parallel_size, or raise "
                "hardware.gpu_memory_gb if it was set incorrectly. See docs/SIZING.md."
            )
        return self

    @model_validator(mode="after")
    def _ports_sane(self) -> "StackConfig":
        if self.stack.http_port == self.stack.https_port:
            raise ValueError("stack.http_port and stack.https_port must differ")
        for name, port in (("http_port", self.stack.http_port), ("https_port", self.stack.https_port)):
            if port in RESERVED_HOST_PORTS:
                raise ValueError(f"stack.{name}={port} collides with a reserved host port (SSH)")
        return self

    @model_validator(mode="after")
    def _ollama_requires_models_when_enabled(self) -> "StackConfig":
        if self.ollama.enabled and not self.ollama.models:
            raise ValueError("ollama.enabled is true but ollama.models is empty")
        return self

    @model_validator(mode="after")
    def _finetune_base_model_valid(self) -> "StackConfig":
        if not self.finetune.enabled:
            return self
        enabled_ids = {m.id for m in self.models if m.enabled}
        if not self.finetune.base_model or self.finetune.base_model not in enabled_ids:
            raise ValueError(
                f"finetune.enabled is true but finetune.base_model "
                f"'{self.finetune.base_model}' must be the id of an ENABLED model. "
                f"Enabled models: {sorted(enabled_ids) or '(none)'}"
            )
        return self

    @model_validator(mode="after")
    def _finetune_pause_models_valid(self) -> "StackConfig":
        if not self.finetune.enabled:
            return self
        all_ids = {m.id for m in self.models}
        unknown = [p for p in self.finetune.pause_models if p not in all_ids]
        if unknown:
            raise ValueError(f"finetune.pause_models references unknown model id(s): {unknown}")
        return self

    @model_validator(mode="after")
    def _finetune_gpus_within_hardware(self) -> "StackConfig":
        if not self.finetune.enabled:
            return self
        if isinstance(self.hardware.gpus, int):
            max_allowed = self.hardware.gpus
            for g in self.finetune.gpus:
                if g >= max_allowed:
                    raise ValueError(
                        f"finetune.gpus requests GPU index {g} but "
                        f"hardware.gpus={max_allowed} (valid indices: 0..{max_allowed - 1})"
                    )
        return self


def _available_presets() -> list[str]:
    if not MODELS_DIR.is_dir():
        return []
    return [
        str(p.relative_to(MODELS_DIR)).replace("\\", "/")[: -len(".yaml")]
        for p in MODELS_DIR.rglob("*.yaml")
    ]


def _load_preset(preset_id: str) -> dict:
    path = MODELS_DIR / f"{preset_id}.yaml"
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_stack(path: Path) -> StackConfig:
    """Load + validate stack.yaml. Raises SystemExit with a readable message on failure."""
    if not path.is_file():
        print(f"error: config file not found: {path}", file=sys.stderr)
        raise SystemExit(1)
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    try:
        return StackConfig.model_validate(raw)
    except ValidationError as e:
        print(f"error: {path} failed validation:\n", file=sys.stderr)
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"])
            print(f"  - {loc}: {err['msg']}" if loc else f"  - {err['msg']}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    cfg_path = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT / "stack.yaml"
    cfg = load_stack(cfg_path)
    print(f"OK: {cfg_path} is valid ({len(cfg.models)} model entries, "
          f"{sum(1 for m in cfg.models if m.enabled)} enabled)")
