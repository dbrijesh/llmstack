"""GET /console/api/* -- everything the console frontend polls.

Every number here is derived from real sources this stack already runs:
LiteLLM's own spend logs/team list (Postgres-backed) and Prometheus (already
scraping dcgm-exporter, vLLM's /metrics, LiteLLM's own /metrics callback).
Nothing here is simulated -- if a frontier fallback model isn't configured,
savings fields come back null/zero rather than a fabricated number.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Query

from app import prometheus_client, spend
from app.litellm_client import litellm_client
from app.litellm_config_reader import load_policy

router = APIRouter(prefix="/console/api", tags=["console"])


async def _spend_logs_window(hours: int) -> list[dict]:
    # Deliberately does not use LiteLLM's start_date/end_date query params --
    # confirmed live that passing them switches /spend/logs to a completely
    # different, daily-aggregated response shape ({"models": {name: spend},
    # "startTime": "2026-08-04"}, no per-request model/token fields at all)
    # instead of the per-request rows every caller here needs. Fetch
    # everything and filter client-side by each row's real timestamp instead.
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    logs = await litellm_client.spend_logs()
    out = []
    for r in logs:
        ts = spend.row_timestamp(r)
        if ts is not None and start <= ts <= end:
            out.append(r)
    return out


@router.get("/summary")
async def summary(hours: int = Query(24, ge=1, le=24 * 30)) -> dict:
    policy = load_policy()
    logs = await _spend_logs_window(hours)

    total_spend = sum(spend.row_spend(r) for r in logs)
    total_requests = len(logs)
    total_prompt_tokens = sum(spend.row_prompt_tokens(r) for r in logs)
    total_completion_tokens = sum(spend.row_completion_tokens(r) for r in logs)
    cache_hits = sum(1 for r in logs if spend.row_cache_hit(r))
    cache_hit_rate = (cache_hits / total_requests) if total_requests else 0.0

    frontier_id = policy.frontier_fallback_model
    frontier_equivalent_cost = None
    saved_usd = None
    saved_pct = None
    if frontier_id:
        frontier_pricing = policy.pricing(frontier_id)
        frontier_equivalent_cost = sum(spend.frontier_equivalent_cost(r, frontier_pricing) for r in logs)
        saved_usd = frontier_equivalent_cost - total_spend
        saved_pct = (saved_usd / frontier_equivalent_cost * 100) if frontier_equivalent_cost > 0 else 0.0

    gpu_util, gpu_mem_gb, gpu_mem_total_gb, p50_latency_s, p95_latency_s, p99_latency_s = await asyncio.gather(
        prometheus_client.gpu_utilization_pct(),
        prometheus_client.gpu_memory_used_gb(),
        prometheus_client.gpu_memory_total_gb(),
        prometheus_client.gateway_p50_latency_s(),
        prometheus_client.gateway_p95_latency_s(),
        prometheus_client.gateway_p99_latency_s(),
    )

    return {
        "window_hours": hours,
        "total_spend_usd": round(total_spend, 4),
        "total_requests": total_requests,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "cache_hit_rate": round(cache_hit_rate, 4),
        "frontier_fallback_model": frontier_id,
        "frontier_equivalent_cost_usd": round(frontier_equivalent_cost, 4) if frontier_equivalent_cost is not None else None,
        "saved_usd": round(saved_usd, 4) if saved_usd is not None else None,
        "saved_pct": round(saved_pct, 2) if saved_pct is not None else None,
        "gpu_utilization_pct": round(gpu_util, 1) if gpu_util is not None else None,
        "gpu_memory_used_gb": round(gpu_mem_gb, 1) if gpu_mem_gb is not None else None,
        "gpu_memory_total_gb": round(gpu_mem_total_gb, 1) if gpu_mem_total_gb is not None else None,
        "p50_latency_s": round(p50_latency_s, 3) if p50_latency_s is not None else None,
        "p95_latency_s": round(p95_latency_s, 3) if p95_latency_s is not None else None,
        "p99_latency_s": round(p99_latency_s, 3) if p99_latency_s is not None else None,
    }


@router.get("/timeseries")
async def timeseries(hours: int = Query(24, ge=1, le=24 * 30)) -> dict:
    policy = load_policy()
    logs = await _spend_logs_window(hours)
    frontier_id = policy.frontier_fallback_model
    frontier_pricing = policy.pricing(frontier_id) if frontier_id else None

    buckets: dict[str, dict] = defaultdict(lambda: {"actual_cost_usd": 0.0, "frontier_equivalent_cost_usd": 0.0, "requests": 0})
    for r in logs:
        ts = spend.row_timestamp(r)
        if ts is None:
            continue
        key = spend.bucket_hour(ts)
        buckets[key]["actual_cost_usd"] += spend.row_spend(r)
        buckets[key]["requests"] += 1
        if frontier_pricing is not None:
            buckets[key]["frontier_equivalent_cost_usd"] += spend.frontier_equivalent_cost(r, frontier_pricing)

    points = [
        {
            "ts": ts,
            "actual_cost_usd": round(v["actual_cost_usd"], 4),
            "frontier_equivalent_cost_usd": round(v["frontier_equivalent_cost_usd"], 4) if frontier_pricing else None,
            "requests": v["requests"],
        }
        for ts, v in sorted(buckets.items())
    ]
    return {"frontier_fallback_model": frontier_id, "points": points}


@router.get("/fleet")
async def fleet(hours: int = Query(24, ge=1, le=24 * 30)) -> dict:
    policy = load_policy()
    logs = await _spend_logs_window(hours)

    per_model: dict[str, dict] = defaultdict(lambda: {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "spend_usd": 0.0, "cache_hits": 0})
    for r in logs:
        m = per_model[spend.row_model(r)]
        m["requests"] += 1
        m["prompt_tokens"] += spend.row_prompt_tokens(r)
        m["completion_tokens"] += spend.row_completion_tokens(r)
        m["spend_usd"] += spend.row_spend(r)
        if spend.row_cache_hit(r):
            m["cache_hits"] += 1

    gpu_util, gpu_mem_gb = await asyncio.gather(
        prometheus_client.gpu_utilization_pct(), prometheus_client.gpu_memory_used_gb()
    )

    models = []
    for model_id in policy.model_names:
        stats = per_model.get(model_id, {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "spend_usd": 0.0, "cache_hits": 0})
        models.append(
            {
                "id": model_id,
                "kind": "external" if model_id in policy.external_model_names else "local",
                "requests": stats["requests"],
                "prompt_tokens": stats["prompt_tokens"],
                "completion_tokens": stats["completion_tokens"],
                "spend_usd": round(stats["spend_usd"], 4),
                "cache_hit_rate": round(stats["cache_hits"] / stats["requests"], 4) if stats["requests"] else 0.0,
                "pricing": policy.pricing(model_id),
            }
        )

    return {
        "models": models,
        # Aggregate, not per-model -- DCGM reports per-GPU-device, and local
        # models on this stack commonly share a GPU (see CLAUDE.md gotcha
        # #9/#13), so there's no reliable per-model attribution to report.
        "gpu_utilization_pct": round(gpu_util, 1) if gpu_util is not None else None,
        "gpu_memory_used_gb": round(gpu_mem_gb, 1) if gpu_mem_gb is not None else None,
    }


@router.get("/policy")
async def policy_route() -> dict:
    policy = load_policy()
    return {
        "cache_enabled": policy.cache_enabled,
        "frontier_fallback_model": policy.frontier_fallback_model,
        "fallback_chain": policy.fallback_chain,
        "context_window_fallback_chain": policy.context_window_fallback_chain,
        "local_models": policy.local_model_names,
        "external_models": policy.external_model_names,
    }


@router.get("/budgets")
async def budgets() -> dict:
    teams = await litellm_client.team_list()
    out = []
    for t in teams:
        out.append(
            {
                "team_id": t.get("team_id"),
                "team_alias": t.get("team_alias") or t.get("team_id"),
                "max_budget": t.get("max_budget"),
                "spend": t.get("spend"),
                "models": t.get("models") or [],
            }
        )
    return {"teams": out}


@router.get("/requests/recent")
async def recent_requests(limit: int = Query(50, ge=1, le=500), hours: int = Query(24, ge=1, le=24 * 30)) -> dict:
    policy = load_policy()
    logs = await _spend_logs_window(hours)
    frontier_id = policy.frontier_fallback_model
    frontier_pricing = policy.pricing(frontier_id) if frontier_id else None

    rows = []
    for r in logs:
        ts = spend.row_timestamp(r)
        model_id = spend.row_model(r)
        actual_cost = spend.row_spend(r)
        frontier_cost = spend.frontier_equivalent_cost(r, frontier_pricing) if frontier_pricing else None
        rows.append(
            {
                "ts": ts.isoformat() if ts else None,
                "model": model_id,
                "kind": "external" if model_id in policy.external_model_names else "local",
                "prompt_tokens": spend.row_prompt_tokens(r),
                "completion_tokens": spend.row_completion_tokens(r),
                "cost_usd": round(actual_cost, 6),
                "saved_usd": round(frontier_cost - actual_cost, 6) if frontier_cost is not None else None,
                "cache_hit": spend.row_cache_hit(r),
            }
        )
    rows.sort(key=lambda r: r["ts"] or "", reverse=True)
    return {"requests": rows[:limit]}
