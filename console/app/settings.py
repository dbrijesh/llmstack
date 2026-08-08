"""Runtime settings, sourced from the env vars docker-compose.yaml.j2 sets on
the `console` service (see scripts/templates/docker-compose.yaml.j2's
"LAYER 6 -- CONSOLE" block) plus fixed container-internal paths that match
that same block's volume mounts.
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", case_sensitive=True)

    LITELLM_MASTER_KEY: str = ""
    REFRESH_INTERVAL_S: int = 5

    # Internal docker-network addresses -- same hostnames the rest of the
    # stack already uses (gateway/nginx/nginx.conf.j2, litellm-config.yaml.j2).
    LITELLM_BASE_URL: str = "http://litellm:4000"
    PROMETHEUS_BASE_URL: str = "http://prometheus:9090"

    # Mounted read-only from generated/litellm-config.yaml (see
    # docker-compose.yaml.j2's `console` volumes) -- the single source of
    # truth for the actual configured routing policy + per-model pricing,
    # so the console never has to duplicate/guess that config.
    LITELLM_CONFIG_PATH: Path = Path("/app/litellm-config.yaml")


settings = Settings()
