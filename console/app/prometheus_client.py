"""Thin httpx wrapper for Prometheus's HTTP query API -- reuses metrics this
stack already scrapes (dcgm-exporter for GPU, vLLM's own /metrics, nginx
p50/p95/p99 via nginx-exporter) rather than inventing a new metrics path.
"""
from __future__ import annotations

from typing import Optional

import httpx

from app.settings import settings


async def instant_query(promql: str) -> Optional[float]:
    """Runs a PromQL instant query, returns the first result's scalar value
    (or None if the query has no result -- e.g. a metric that doesn't exist
    on this stack, which is a normal/expected condition, not an error)."""
    async with httpx.AsyncClient(base_url=settings.PROMETHEUS_BASE_URL, timeout=10.0) as client:
        try:
            resp = await client.get("/api/v1/query", params={"query": promql})
            resp.raise_for_status()
        except httpx.HTTPError:
            return None
        data = resp.json()
        result = (data.get("data") or {}).get("result") or []
        if not result:
            return None
        try:
            return float(result[0]["value"][1])
        except (KeyError, IndexError, ValueError, TypeError):
            return None


async def gpu_utilization_pct() -> Optional[float]:
    return await instant_query("avg(DCGM_FI_DEV_GPU_UTIL)")


async def gpu_memory_used_gb() -> Optional[float]:
    val = await instant_query("sum(DCGM_FI_DEV_FB_USED)")
    return val / 1024 if val is not None else None  # DCGM reports MiB


async def gpu_memory_total_gb() -> Optional[float]:
    # This exporter build has no DCGM_FI_DEV_FB_TOTAL series, only _USED/_FREE.
    val = await instant_query("sum(DCGM_FI_DEV_FB_USED) + sum(DCGM_FI_DEV_FB_FREE)")
    return val / 1024 if val is not None else None  # DCGM reports MiB


async def _gateway_latency_quantile_s(q: float) -> Optional[float]:
    """Same histogram/query shape as gateway_p95_latency_s below, just a
    different quantile -- kept as one parameterized helper so p50/p95/p99
    can't drift out of sync with each other."""
    return await instant_query(
        f"histogram_quantile({q}, sum(rate(litellm_llm_api_latency_metric_bucket[5m])) by (le))"
    )


async def gateway_p50_latency_s() -> Optional[float]:
    return await _gateway_latency_quantile_s(0.50)


async def gateway_p95_latency_s() -> Optional[float]:
    """P95 end-to-end request latency as measured by LiteLLM itself (gateway
    hop + upstream inference) -- same metric + query the LLM Usage Grafana
    dashboard plots (observability/grafana/dashboards/llm-usage.json), so
    this number matches what Grafana already shows. Not broken out per-model
    here since that dashboard doesn't establish a confirmed per-model label
    name for this metric to filter on -- add that once verified against a
    live deployment rather than guessing a label that might silently
    no-op-match."""
    return await _gateway_latency_quantile_s(0.95)


async def gateway_p99_latency_s() -> Optional[float]:
    return await _gateway_latency_quantile_s(0.99)
