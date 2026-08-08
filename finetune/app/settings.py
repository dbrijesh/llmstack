"""Runtime settings, sourced from the env vars docker-compose.yaml.j2 sets on
the `finetune` service (see scripts/templates/docker-compose.yaml.j2's
"LAYER 5 -- FINE-TUNING" block) plus fixed container-internal paths that
match that same block's volume mounts.
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", case_sensitive=True)

    HF_TOKEN: str = ""
    BASE_MODEL_ID: str = ""
    BASE_MODEL_HF_REPO: str = ""
    BASE_MODEL_SERVICE_NAME: str = ""
    PAUSE_MODEL_CONTAINERS: str = ""
    FINETUNE_LOCAL_GPU_INDICES: str = "0"
    LITELLM_MASTER_KEY: str = ""
    LITELLM_MODEL_PREFIX: str = "ft-"
    AUTO_DEPLOY_ENABLED: bool = True
    MAX_CONCURRENT_JOBS: int = 1
    MAX_UPLOAD_MB: int = 200

    # Fixed container-internal paths -- match the bind mounts in
    # docker-compose.yaml.j2, not independently configurable via env.
    DATASETS_DIR: Path = Path("/data/datasets")
    CHECKPOINTS_DIR: Path = Path("/data/checkpoints")
    ADAPTERS_DIR: Path = Path("/data/adapters")
    DB_DIR: Path = Path("/data/db")

    # Internal docker-network addresses, same hostnames the rest of the
    # stack already uses (gateway/nginx/nginx.conf.j2, litellm-config.yaml.j2).
    LITELLM_BASE_URL: str = "http://litellm:4000"

    @property
    def base_model_url(self) -> str:
        return f"http://{self.BASE_MODEL_SERVICE_NAME}:8000"

    @property
    def pause_model_containers(self) -> list[str]:
        return [n.strip() for n in self.PAUSE_MODEL_CONTAINERS.split(",") if n.strip()]

    @property
    def local_gpu_indices(self) -> list[int]:
        return [int(i) for i in self.FINETUNE_LOCAL_GPU_INDICES.split(",") if i.strip()]

    @property
    def db_path(self) -> Path:
        return self.DB_DIR / "finetune.sqlite3"


settings = Settings()

for _dir in (settings.DATASETS_DIR, settings.CHECKPOINTS_DIR, settings.ADAPTERS_DIR, settings.DB_DIR):
    _dir.mkdir(parents=True, exist_ok=True)
