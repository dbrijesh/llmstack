"""Stop/start the vLLM containers that share a GPU with a fine-tuning run.

Only ever targets container names supplied via the PAUSE_MODEL_CONTAINERS
env var (rendered by scripts/render.py from stack.yaml's `finetune:` config
-- see _finetune_pause_model_ids) plus, transitively, the base model's own
container (which is always included in that list, see render.py). This
module never accepts a container name from a request body, dataset, or CLI
argument -- that allowlist-by-config-only design is the mitigation for
mounting /var/run/docker.sock into this container (see docs/SECURITY.md).
"""
import argparse
import logging
import os
import sys
import time

import docker
from docker.errors import NotFound

logger = logging.getLogger("gpu_control.docker_ctl")

HEALTHY_POLL_INTERVAL_S = 3
# Weights reload from the already-warm HF cache (no re-download), but the
# vLLM engine still needs to re-init CUDA graphs etc. -- generous headroom.
# Bumped from 300s: a real resume of qwen3-coder-30b-a3b took just over 300s
# even without a concurrent-start race (see the sequential start/wait fix in
# resume_containers() above), so 300s had ~no margin even in the good case.
DEFAULT_START_TIMEOUT_S = 480


def _client() -> docker.DockerClient:
    return docker.from_env()


def _allowed_container_names() -> list[str]:
    raw = os.environ.get("PAUSE_MODEL_CONTAINERS", "")
    return [name.strip() for name in raw.split(",") if name.strip()]


def pause_containers(client: "docker.DockerClient | None" = None) -> list[str]:
    """Stops every container in the PAUSE_MODEL_CONTAINERS allowlist that is
    currently running. Returns the names actually stopped -- idempotent, a
    container that's already stopped is left alone and omitted."""
    client = client or _client()
    stopped = []
    for name in _allowed_container_names():
        try:
            container = client.containers.get(name)
        except NotFound:
            logger.warning("pause: container %s not found, skipping", name)
            continue
        if container.status == "running":
            logger.info("pausing %s", name)
            container.stop(timeout=30)
            stopped.append(name)
        else:
            logger.info("pause: %s already %s, skipping", name, container.status)
    return stopped


def resume_containers(
    client: "docker.DockerClient | None" = None,
    wait_healthy: bool = True,
    timeout_s: int = DEFAULT_START_TIMEOUT_S,
) -> list[str]:
    """Starts every container in the PAUSE_MODEL_CONTAINERS allowlist that
    isn't already running, then (optionally) blocks until each reports a
    Docker healthcheck status of `healthy` -- so job_runner.py can be sure
    inference is actually serving again before marking the run done.

    Starts and waits ONE container at a time (start -> wait healthy -> next),
    not start-all-then-wait-all. Colocated GPU-sharing vLLM containers race
    for the same GPU's memory/CUDA-graph-init if started concurrently, which
    can make the larger one blow past a timeout that would otherwise be
    comfortable (same failure class as scaling gpu_memory_utilization races
    documented in CLAUDE.md's gotcha #20, just hit via this in-app resume
    path instead of `compose --force-recreate`)."""
    client = client or _client()
    started = []
    for name in _allowed_container_names():
        try:
            container = client.containers.get(name)
        except NotFound:
            logger.warning("resume: container %s not found, skipping", name)
            continue
        if container.status != "running":
            logger.info("resuming %s", name)
            container.start()
            started.append(name)
            if wait_healthy:
                _wait_healthy(client, name, timeout_s)
        else:
            logger.info("resume: %s already running, skipping", name)
            if wait_healthy:
                _wait_healthy(client, name, timeout_s)
    return started


def _wait_healthy(client: docker.DockerClient, name: str, timeout_s: int) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            container = client.containers.get(name)
        except NotFound:
            return  # nothing to wait for
        container.reload()
        health = container.attrs.get("State", {}).get("Health", {})
        status = health.get("Status")
        if status is None:
            return  # no healthcheck defined on this container -- nothing to wait for
        if status == "healthy":
            logger.info("%s is healthy", name)
            return
        if status == "unhealthy":
            raise RuntimeError(f"{name} reported unhealthy while waiting for it to resume")
        time.sleep(HEALTHY_POLL_INTERVAL_S)
    raise TimeoutError(f"{name} did not become healthy within {timeout_s}s")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["pause", "resume"])
    parser.add_argument("--no-wait", action="store_true", help="resume: don't block until containers report healthy")
    parser.add_argument("--timeout", type=int, default=DEFAULT_START_TIMEOUT_S)
    args = parser.parse_args()

    if not _allowed_container_names():
        print("PAUSE_MODEL_CONTAINERS is empty -- nothing to do", file=sys.stderr)
        sys.exit(1)

    if args.action == "pause":
        stopped = pause_containers()
        print(f"stopped: {stopped}")
    else:
        started = resume_containers(wait_healthy=not args.no_wait, timeout_s=args.timeout)
        print(f"started: {started}")


if __name__ == "__main__":
    main()
