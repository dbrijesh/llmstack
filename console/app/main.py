"""FastAPI entrypoint. Mirrors finetune/app/main.py's structure:

  - GET /healthz     container-internal Docker healthcheck only.
  - /console/...     everything reachable through nginx's
                     `location /console/` -- the JSON API under
                     /console/api/... plus the built SPA served as static
                     files at /console/ itself (frontend/dist/, Phase 3).

Unlike finetune, this service holds no docker.sock and does no writes -- it
only reads from LiteLLM's admin API, Prometheus, and the rendered
litellm-config.yaml mounted read-only.
"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.routes import router

app = FastAPI(title="llm-stack console")

# Router first: FastAPI/Starlette matches routes in registration order, and
# the catch-all static mount below must not shadow /console/api/*.
app.include_router(router)


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


_frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if _frontend_dist.is_dir():
    app.mount("/console", StaticFiles(directory=_frontend_dist, html=True), name="frontend")
