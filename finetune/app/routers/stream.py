import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from sse_starlette.sse import EventSourceResponse

from app import db, job_runner

router = APIRouter(prefix="/finetune/api/runs", tags=["stream"])

PING_INTERVAL_S = 15


@router.get("/{run_id}/stream")
async def stream_run(run_id: str, request: Request) -> EventSourceResponse:
    """Server-Sent Events stream of a run's metrics.

    Always replays everything already recorded in SQLite first, so a client
    that connects mid-run (or after the run already finished) sees full
    history, then -- for a still-running run -- switches to live push via
    job_runner's in-memory per-run subscriber queues.
    """
    if db.get_run(run_id) is None:
        raise HTTPException(404, "run not found")

    async def event_gen():
        for m in db.list_metrics(run_id):
            payload = json.loads(m["payload_json"])
            yield {"event": "metric", "data": json.dumps({**payload, "_id": m["id"]})}

        current = db.get_run(run_id)
        if current and current["status"] in db.TERMINAL_STATUSES:
            yield {"event": "end", "data": json.dumps({"status": current["status"]})}
            return

        q = job_runner.subscribe(run_id)
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(q.get(), timeout=PING_INTERVAL_S)
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
                    continue
                yield {"event": "metric", "data": json.dumps(event)}
                if event.get("event") in ("done", "error", "cancelled"):
                    final = db.get_run(run_id)
                    status = final["status"] if final else "unknown"
                    yield {"event": "end", "data": json.dumps({"status": status})}
                    break
        finally:
            job_runner.unsubscribe(run_id, q)

    return EventSourceResponse(event_gen())
