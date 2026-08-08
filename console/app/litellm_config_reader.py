"""Reads the rendered generated/litellm-config.yaml (mounted read-only into
this container -- see docker-compose.yaml.j2's `console` volumes) to expose
the *actual* configured routing policy and per-model pricing. This is the
single source of truth: rather than duplicating stack.yaml's model/pricing
knowledge in this service too, just read what render.py already produced.
"""
from __future__ import annotations

from typing import Optional

import yaml

from app.settings import settings


class RoutingPolicy:
    def __init__(self, raw: dict):
        self._raw = raw

    @property
    def model_names(self) -> list[str]:
        return [m["model_name"] for m in self._raw.get("model_list", [])]

    @property
    def local_model_names(self) -> list[str]:
        return [
            m["model_name"] for m in self._raw.get("model_list", [])
            if not m.get("litellm_params", {}).get("model", "").startswith("bedrock/")
        ]

    @property
    def external_model_names(self) -> list[str]:
        return [
            m["model_name"] for m in self._raw.get("model_list", [])
            if m.get("litellm_params", {}).get("model", "").startswith("bedrock/")
        ]

    def pricing(self, model_name: str) -> dict:
        for m in self._raw.get("model_list", []):
            if m["model_name"] == model_name:
                info = m.get("model_info") or {}
                return {
                    "input_cost_per_token": float(info.get("input_cost_per_token", 0.0) or 0.0),
                    "output_cost_per_token": float(info.get("output_cost_per_token", 0.0) or 0.0),
                }
        return {"input_cost_per_token": 0.0, "output_cost_per_token": 0.0}

    @property
    def frontier_fallback_model(self) -> Optional[str]:
        """The single model every local model falls back to, if configured
        (stack.yaml: gateway.litellm.frontier_fallback_model) -- derived from
        the rendered `fallbacks` block rather than re-reading stack.yaml,
        since this file is the actual applied config."""
        fallbacks = (self._raw.get("litellm_settings") or {}).get("fallbacks") or []
        targets: set[str] = set()
        for entry in fallbacks:
            for _from, to in entry.items():
                targets.update(to)
        if len(targets) == 1:
            return next(iter(targets))
        return None

    @property
    def fallback_chain(self) -> list[dict]:
        """[{"from": "qwen3-coder-30b-a3b", "to": ["bedrock-claude-sonnet"]}, ...]"""
        fallbacks = (self._raw.get("litellm_settings") or {}).get("fallbacks") or []
        return [{"from": k, "to": v} for entry in fallbacks for k, v in entry.items()]

    @property
    def context_window_fallback_chain(self) -> list[dict]:
        cwf = (self._raw.get("litellm_settings") or {}).get("context_window_fallbacks") or []
        return [{"from": k, "to": v} for entry in cwf for k, v in entry.items()]

    @property
    def cache_enabled(self) -> bool:
        return bool((self._raw.get("litellm_settings") or {}).get("cache", False))


def load_policy() -> RoutingPolicy:
    # Not cached across the process lifetime with lru_cache since the mounted
    # file only changes on a `./llmstack render` + service recreate, which
    # already recreates this container -- a fresh read per call is cheap
    # (small YAML file) and keeps this simple/always-fresh.
    if not settings.LITELLM_CONFIG_PATH.is_file():
        return RoutingPolicy({})
    with open(settings.LITELLM_CONFIG_PATH, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return RoutingPolicy(raw)
