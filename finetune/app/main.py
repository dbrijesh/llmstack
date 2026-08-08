"""FastAPI entrypoint. Two independent route trees, matching how nginx
proxies this container (see gateway/nginx/nginx.conf.j2):

  - GET /healthz    container-internal Docker healthcheck only, hit
                    directly at the container's own root path (see
                    docker-compose.yaml.j2's HEALTHCHECK for this service).
  - /finetune/...   everything reachable through nginx's
                    `location /finetune/` (proxy_pass preserves the
                    prefix) -- the JSON API under /finetune/api/... plus
                    the static console served at /finetune/ itself
                    (static_console/index.html -- a single self-contained
                    page, no build step, styled after finetune-console.html).
"""
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.db import init_db
from app.routers import datasets, runs, stream

# Without this, the root logger has no configured handler/level, so Python's
# logging.lastResort fallback silently drops every INFO-level logger.info()
# call app-wide (job_runner.py's training-subprocess passthrough,
# gpu_control/docker_ctl.py's pause/resume progress) and only WARNING+ ever
# reaches `docker logs` -- found while debugging a run whose container logs
# showed literally nothing during an active training window.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="llm-stack finetune")

init_db()

# Routers first: FastAPI/Starlette matches routes in registration order, and
# the catch-all static mount below must not shadow /finetune/api/*.
app.include_router(runs.router)
app.include_router(datasets.router)
app.include_router(stream.router)


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


_static_console = Path(__file__).resolve().parent / "static_console"
if _static_console.is_dir():
    app.mount("/finetune", StaticFiles(directory=_static_console, html=True), name="static_console")
