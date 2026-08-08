"""Poll actual GPU memory via NVML until the fine-tuning job's target GPUs
have enough free memory to start training.

Stopping a vLLM container (docker_ctl.pause_containers) doesn't instantly
release CUDA memory -- the process needs a moment to tear down its context
after `docker stop` returns. job_runner.py calls wait_for_free_memory()
after pausing, before launching the training subprocess, so a training run
doesn't OOM-race a still-unwinding vLLM process.
"""
import argparse
import logging
import time

import pynvml

logger = logging.getLogger("gpu_control.gpu_wait")

DEFAULT_POLL_INTERVAL_S = 2.0
DEFAULT_TIMEOUT_S = 120.0


def free_memory_mb(gpu_index: int) -> int:
    handle = pynvml.nvmlDeviceGetHandleByIndex(gpu_index)
    info = pynvml.nvmlDeviceGetMemoryInfo(handle)
    return info.free // (1024 * 1024)


def wait_for_free_memory(
    gpu_indices: list[int],
    min_free_mb: int,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
) -> None:
    pynvml.nvmlInit()
    try:
        deadline = time.monotonic() + timeout_s
        while True:
            free = {i: free_memory_mb(i) for i in gpu_indices}
            if all(mb >= min_free_mb for mb in free.values()):
                logger.info("GPU memory free: %s (>= %dMB required)", free, min_free_mb)
                return
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"GPUs {gpu_indices} did not free {min_free_mb}MB within "
                    f"{timeout_s}s (last seen: {free})"
                )
            logger.info("waiting for GPU memory: %s (need >= %dMB)", free, min_free_mb)
            time.sleep(poll_interval_s)
    finally:
        pynvml.nvmlShutdown()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu", type=int, action="append", required=True, dest="gpus",
                         help="GPU index to check; repeat for multiple GPUs")
    parser.add_argument("--min-free-mb", type=int, required=True)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL_S)
    args = parser.parse_args()

    wait_for_free_memory(args.gpus, args.min_free_mb, args.timeout, args.poll_interval)


if __name__ == "__main__":
    main()
