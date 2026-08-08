"""Helpers for turning LiteLLM's raw /spend/logs rows into the numbers the
console shows. Every field is read defensively (`.get(..., default)`) since
these rows come straight from LiteLLM's own DB schema, which this project
doesn't control and hasn't live-verified this session (see litellm_client.py).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional


def row_model(row: dict) -> str:
    return row.get("model") or row.get("model_id") or "unknown"


def row_prompt_tokens(row: dict) -> int:
    return int(row.get("prompt_tokens") or 0)


def row_completion_tokens(row: dict) -> int:
    return int(row.get("completion_tokens") or 0)


def row_spend(row: dict) -> float:
    return float(row.get("spend") or 0.0)


def row_cache_hit(row: dict) -> bool:
    v = row.get("cache_hit")
    return bool(v) and str(v).lower() not in ("false", "none", "0", "")


def row_timestamp(row: dict) -> Optional[datetime]:
    raw = row.get("startTime") or row.get("start_time") or row.get("created_at")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None


def frontier_equivalent_cost(row: dict, frontier_pricing: dict) -> float:
    """What this single request would have cost if routed to the frontier
    model instead of whatever model actually served it -- real logged token
    counts x the frontier model's real configured pricing, not a simulated
    number."""
    prompt = row_prompt_tokens(row)
    completion = row_completion_tokens(row)
    return (
        prompt * frontier_pricing.get("input_cost_per_token", 0.0)
        + completion * frontier_pricing.get("output_cost_per_token", 0.0)
    )


def bucket_hour(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")
