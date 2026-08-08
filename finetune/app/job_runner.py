"""Orchestrates one fine-tuning run end to end: pause inference -> wait for
GPU memory to actually free -> run app/training/train.py as a subprocess,
streaming its FT_EVENT stdout lines into the DB and any live SSE
subscribers -> resume inference -> hot-load + register the adapter.

Runs as an in-process asyncio task per run (bounded by MAX_CONCURRENT_JOBS,
which in practice is 1 -- GPU pausing means concurrent runs would fight over
the same GPU anyway). A subprocess (not an in-process training call) is
used deliberately so a CUDA OOM or crash can't take this API process down
with it, and so cancellation is a clean process kill rather than trying to
interrupt a HF Trainer loop.
"""
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Optional

from app import db
from app.deploy import litellm_register, vllm_lora
from app.gpu_control import docker_ctl, gpu_wait
from app.settings import settings

logger = logging.getLogger("job_runner")

_semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_JOBS)
_running_procs: dict[str, asyncio.subprocess.Process] = {}
_subscribers: dict[str, list[asyncio.Queue]] = {}
# terminate()-ing the training subprocess makes it exit non-zero, which
# _stream_training_subprocess turns into a RuntimeError like any other
# training crash -- this tracks which of those are actually a requested
# cancellation, so _run's except-Exception handler can report "cancelled"
# instead of "failed" with a misleading "exited with code -15" message.
_cancel_requested: set[str] = set()

# Training needs headroom beyond just the paused model's weights -- matches
# the feasibility estimate (2.3GB 4-bit weights + up to ~10GB activations at
# batch=4/seq_len=2048 with grad checkpointing). Conservative floor so we
# don't race a still-unwinding vLLM process into a training-time OOM.
MIN_FREE_GPU_MB = 12000
GPU_FREE_TIMEOUT_S = 120


def subscribe(run_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _subscribers.setdefault(run_id, []).append(q)
    return q


def unsubscribe(run_id: str, q: asyncio.Queue) -> None:
    subs = _subscribers.get(run_id, [])
    if q in subs:
        subs.remove(q)


def _broadcast(run_id: str, event: dict) -> None:
    db.insert_metric(run_id, event)
    for q in _subscribers.get(run_id, []):
        q.put_nowait(event)


def start_run(run_id: str) -> None:
    asyncio.create_task(_run(run_id))


async def cancel_run(run_id: str) -> bool:
    proc = _running_procs.get(run_id)
    if proc and proc.returncode is None:
        _cancel_requested.add(run_id)
        proc.terminate()
        return True
    run = db.get_run(run_id)
    if run and run["status"] == "queued":
        db.set_status(run_id, "cancelled")
        _broadcast(run_id, {"event": "cancelled"})
        return True
    return False


async def _run(run_id: str) -> None:
    async with _semaphore:
        run = db.get_run(run_id)
        if run is None or run["status"] == "cancelled":
            return
        try:
            await _run_inner(run_id, run)
        except asyncio.CancelledError:
            db.set_status(run_id, "cancelled")
            _broadcast(run_id, {"event": "cancelled"})
        except Exception as exc:  # noqa: BLE001 - must reach the DB/UI as a failed status, not an unhandled task exception
            if run_id in _cancel_requested:
                # terminate()-ing the subprocess surfaces here as a non-zero
                # exit RuntimeError, not asyncio.CancelledError -- this is a
                # requested cancellation, not a real training failure.
                logger.info("run %s cancelled", run_id)
                db.set_status(run_id, "cancelled")
                _broadcast(run_id, {"event": "cancelled"})
            else:
                logger.exception("run %s failed", run_id)
                db.set_status(run_id, "failed", error_message=str(exc))
                _broadcast(run_id, {"event": "error", "message": str(exc)})
        finally:
            _running_procs.pop(run_id, None)
            _cancel_requested.discard(run_id)


async def _run_inner(run_id: str, run: dict) -> None:
    config = json.loads(run["config_json"])

    db.set_status(run_id, "pausing_inference")
    _broadcast(run_id, {"event": "stage", "stage": "pausing_inference"})
    await asyncio.to_thread(docker_ctl.pause_containers)

    # Two different directories, two different audiences: checkpoint_dir is
    # scratch space for the Trainer's own periodic saves (this container
    # only). adapter_dir is this container's view of the *same host
    # directory* vLLM mounts at /adapters -- see _deploy() below for the
    # vLLM-side path, which is necessarily different from this one.
    checkpoint_dir = str(settings.CHECKPOINTS_DIR / run_id)
    adapter_dir = str(settings.ADAPTERS_DIR / run_id)

    try:
        await asyncio.to_thread(
            gpu_wait.wait_for_free_memory,
            settings.local_gpu_indices,
            MIN_FREE_GPU_MB,
            GPU_FREE_TIMEOUT_S,
        )

        train_config = {
            "base_model_hf_repo": settings.BASE_MODEL_HF_REPO,
            "output_dir": checkpoint_dir,
            "final_adapter_dir": adapter_dir,
            "train_dataset_path": config["train_dataset_path"],
            "val_dataset_path": config.get("val_dataset_path"),
            "hyperparameters": config["hyperparameters"],
        }
        run_dir = settings.DB_DIR / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        config_path = run_dir / "run.json"
        config_path.write_text(json.dumps(train_config))

        db.set_status(run_id, "training", output_dir=adapter_dir)
        _broadcast(run_id, {"event": "stage", "stage": "training"})
        await _stream_training_subprocess(run_id, config_path, config.get("hf_token"))
    finally:
        # Inference must come back up no matter how training ended --
        # success, crash, cancel, or even a GPU-free-memory wait timeout.
        # Without this, an exception above would skip straight to _run's
        # except-Exception handler and leave the base model paused forever.
        db.set_status(run_id, "resuming_inference")
        _broadcast(run_id, {"event": "stage", "stage": "resuming_inference"})
        await asyncio.to_thread(docker_ctl.resume_containers)

    if not settings.AUTO_DEPLOY_ENABLED:
        db.set_status(run_id, "succeeded")
        _broadcast(run_id, {"event": "done"})
        return

    db.set_status(run_id, "deploying")
    _broadcast(run_id, {"event": "stage", "stage": "deploying"})
    try:
        await _deploy(run_id, run["name"])
    except Exception as exc:  # noqa: BLE001 - the adapter is safely on disk regardless of deploy failure
        logger.exception("deploy failed for run %s", run_id)
        db.set_status(run_id, "succeeded_deploy_failed", error_message=str(exc))
        _broadcast(run_id, {"event": "error", "message": f"training succeeded but deploy failed: {exc}"})
        return

    deployed_name = f"{settings.LITELLM_MODEL_PREFIX}{run['name']}"
    db.set_status(run_id, "succeeded", deployed_model_name=deployed_name)
    _broadcast(run_id, {"event": "done", "deployed_model_name": deployed_name})


async def _deploy(run_id: str, run_name: str) -> None:
    lora_name = f"{settings.LITELLM_MODEL_PREFIX}{run_name}"
    # This container sees the finished adapter at settings.ADAPTERS_DIR
    # (/data/adapters/<run_id>), but vLLM mounts the *same host directory*
    # at a different container path (/adapters, see
    # scripts/templates/docker-compose.yaml.j2's per-model lora_enabled
    # volume) -- /v1/load_lora_adapter needs the path as vLLM's own
    # container sees it, not this one's.
    vllm_adapter_path = f"/adapters/{run_id}"
    await vllm_lora.load_lora_adapter(lora_name, vllm_adapter_path)
    await litellm_register.register_model(lora_name, lora_name)


async def redeploy(run_id: str) -> None:
    """Manual retry for a run stuck in succeeded_deploy_failed (adapter is
    already on disk -- see _run_inner's except clause above)."""
    run = db.get_run(run_id)
    if run is None or run["status"] != "succeeded_deploy_failed":
        raise ValueError(f"run {run_id} is not in succeeded_deploy_failed state")
    db.set_status(run_id, "deploying")
    _broadcast(run_id, {"event": "stage", "stage": "deploying"})
    await _deploy(run_id, run["name"])
    deployed_name = f"{settings.LITELLM_MODEL_PREFIX}{run['name']}"
    db.set_status(run_id, "succeeded", deployed_model_name=deployed_name, error_message=None)
    _broadcast(run_id, {"event": "done", "deployed_model_name": deployed_name})


async def _stream_training_subprocess(run_id: str, config_path: Path, hf_token_override: Optional[str]) -> None:
    env = {**_subprocess_base_env(), "HF_TOKEN": hf_token_override or settings.HF_TOKEN}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.training.train", "--config", str(config_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
        cwd="/app",
    )
    _running_procs[run_id] = proc

    assert proc.stdout is not None
    async for raw_line in proc.stdout:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\n")
        if not line:
            continue
        payload = None
        if line.startswith("FT_EVENT "):
            payload = line[len("FT_EVENT "):]
        elif "FT_EVENT " in line:
            # Recovery path: some other unbuffered writer on this merged
            # stdout/stderr stream (tqdm's bare '\r' redraws, a library
            # warning) landed ahead of our print() in the same line. The
            # JSON itself still starts at the last "FT_EVENT " marker, so
            # salvage it instead of silently dropping a real event -- see
            # train.py's disable_tqdm=True comment for the mechanism this
            # guards against.
            logger.warning("run %s: FT_EVENT line had leading noise, recovering: %s", run_id, line)
            payload = line.rsplit("FT_EVENT ", 1)[1]

        if payload is not None:
            try:
                event = json.loads(payload)
            except json.JSONDecodeError:
                logger.warning("run %s: malformed FT_EVENT line: %s", run_id, line)
                continue
            _broadcast(run_id, event)
            if event.get("event") == "error":
                logger.error("run %s: training error: %s", run_id, event.get("message"))
        else:
            logger.info("run %s (train stdout): %s", run_id, line)

    returncode = await proc.wait()
    if returncode != 0:
        raise RuntimeError(f"training subprocess exited with code {returncode}")


def _subprocess_base_env() -> dict:
    import os
    env = dict(os.environ)
    env.pop("HF_TOKEN", None)  # set explicitly by the caller, never inherited implicitly
    return env
