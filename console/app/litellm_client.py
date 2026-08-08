"""Thin httpx wrapper for LiteLLM's admin REST API. Authenticated with
LITELLM_MASTER_KEY -- held server-side only, never sent to the browser (the
console frontend only ever talks to this backend's own /console/api/* routes,
never directly to LiteLLM).

Field names below follow LiteLLM's documented spend-log/team-list shapes.
Not live-verified against a running deployment this session (the previously
documented live instance was unreachable when this was built -- see
CLAUDE.md/docs for its current status) -- every field is read defensively
with `.get(..., default)` so a missing/renamed field degrades to a zero/empty
value instead of a 500, and this should be spot-checked against a real
deployment the first time this feature is actually used.
"""
from __future__ import annotations

from typing import Any, Optional

import httpx

from app.settings import settings


class LiteLLMClient:
    def __init__(self) -> None:
        self._headers = {"Authorization": f"Bearer {settings.LITELLM_MASTER_KEY}"}
        self._base_url = settings.LITELLM_BASE_URL

    async def _get(self, path: str, params: Optional[dict] = None) -> Any:
        async with httpx.AsyncClient(base_url=self._base_url, headers=self._headers, timeout=15.0) as client:
            resp = await client.get(path, params=params)
            resp.raise_for_status()
            return resp.json()

    async def spend_logs(self) -> list[dict]:
        # Deliberately unfiltered: LiteLLM's /spend/logs returns a totally
        # different, daily-aggregated shape when start_date/end_date are
        # passed ({"models": {name: spend}, "startTime": "2026-08-04"}, no
        # per-request model/token fields at all) instead of the per-request
        # rows (model/prompt_tokens/completion_tokens/startTime timestamp)
        # this client's callers need -- confirmed live. Windowing is done
        # client-side in routes.py against the per-request rows instead.
        try:
            data = await self._get("/spend/logs")
        except httpx.HTTPError:
            # Covers both HTTP-level errors (4xx/5xx) and transport-level
            # failures (connection refused/timeout) -- LiteLLM being briefly
            # unreachable (startup ordering, restart, network blip) is a
            # normal condition here, not something that should 500 the
            # console. Degrade to empty rather than propagate.
            return []
        return data if isinstance(data, list) else []

    async def model_info(self) -> list[dict]:
        try:
            data = await self._get("/model/info")
        except httpx.HTTPError:
            return []
        return data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

    async def team_list(self) -> list[dict]:
        try:
            data = await self._get("/team/list")
        except httpx.HTTPError:
            return []
        return data if isinstance(data, list) else []


litellm_client = LiteLLMClient()
