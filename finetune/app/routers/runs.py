import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException

from app import db, job_runner
from app.dataset_utils import DatasetFormatError, materialize_hf_dataset
from app.schemas import DatasetRef, RunCreateRequest, RunResponse
from app.settings import settings

router = APIRouter(prefix="/finetune/api/runs", tags=["runs"])


def _resolve_dataset_path(ref: DatasetRef, kind: str, hf_token: Optional[str]) -> str:
    if ref.source == "upload":
        path = settings.DATASETS_DIR / f"{ref.ref}.jsonl"
        if not path.is_file():
            raise HTTPException(
                400, f"{kind}: unknown upload_id {ref.ref!r} (upload it first via /finetune/api/datasets/upload)"
            )
        return str(path)

    dest = settings.DATASETS_DIR / f"hf-{uuid.uuid4().hex}-{kind}.jsonl"
    try:
        materialize_hf_dataset(ref.ref, ref.split, dest, hf_token)
    except DatasetFormatError as exc:
        raise HTTPException(400, f"{kind}: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - surface HF Hub errors (auth/404/rate-limit) as a 400, not a 500
        raise HTTPException(400, f"{kind}: failed to load HF dataset {ref.ref!r}: {exc}") from exc
    return str(dest)


def _to_response(row: dict) -> RunResponse:
    return RunResponse(**row)


@router.post("", response_model=RunResponse, status_code=201)
async def create_run(req: RunCreateRequest) -> RunResponse:
    active = [r for r in db.list_runs() if r["name"] == req.name and r["status"] not in db.TERMINAL_STATUSES]
    if active:
        raise HTTPException(409, f"a run named {req.name!r} is already active")

    hf_token = req.hf_token or settings.HF_TOKEN or None
    train_path = _resolve_dataset_path(req.train_dataset, "train", hf_token)
    val_path = _resolve_dataset_path(req.val_dataset, "val", hf_token) if req.val_dataset else None

    config = {
        "hyperparameters": req.hyperparameters.model_dump(),
        "train_dataset_path": train_path,
        "val_dataset_path": val_path,
        # Per-run token override, kept only in this in-memory config dict --
        # persisted to config_json in SQLite too, but see db.py/job_runner.py:
        # it's passed to the training subprocess via env, never logged or
        # exposed through any API response (RunResponse has no token field).
        "hf_token": hf_token,
    }
    run_id = db.create_run(
        name=req.name,
        base_model_id=settings.BASE_MODEL_ID,
        config=config,
        train_dataset_source=req.train_dataset.source,
        train_dataset_ref=req.train_dataset.ref,
        val_dataset_source=req.val_dataset.source if req.val_dataset else None,
        val_dataset_ref=req.val_dataset.ref if req.val_dataset else None,
    )
    job_runner.start_run(run_id)
    return _to_response(db.get_run(run_id))


@router.get("", response_model=list[RunResponse])
async def list_runs() -> list[RunResponse]:
    return [_to_response(r) for r in db.list_runs()]


@router.get("/{run_id}", response_model=RunResponse)
async def get_run(run_id: str) -> RunResponse:
    row = db.get_run(run_id)
    if row is None:
        raise HTTPException(404, "run not found")
    return _to_response(row)


@router.post("/{run_id}/cancel")
async def cancel_run(run_id: str) -> dict:
    row = db.get_run(run_id)
    if row is None:
        raise HTTPException(404, "run not found")
    if row["status"] in db.TERMINAL_STATUSES:
        raise HTTPException(409, f"run is already {row['status']}")
    cancelled = await job_runner.cancel_run(run_id)
    if not cancelled:
        raise HTTPException(409, "run could not be cancelled")
    return {"status": "cancelling"}


@router.post("/{run_id}/redeploy", response_model=RunResponse)
async def redeploy_run(run_id: str) -> RunResponse:
    row = db.get_run(run_id)
    if row is None:
        raise HTTPException(404, "run not found")
    if row["status"] != "succeeded_deploy_failed":
        raise HTTPException(409, f"run is {row['status']}, not succeeded_deploy_failed")
    try:
        await job_runner.redeploy(run_id)
    except Exception as exc:  # noqa: BLE001 - surface the deploy failure reason to the caller
        raise HTTPException(500, str(exc)) from exc
    return _to_response(db.get_run(run_id))
