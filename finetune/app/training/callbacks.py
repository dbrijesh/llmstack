"""TrainerCallback that turns transformers Trainer lifecycle hooks into
JSON-line events on stdout.

Each line is prefixed with FT_EVENT so the job runner (app/job_runner.py,
Phase 4) can pick these out of the training subprocess's stdout even when
transformers/trl/bitsandbytes also print their own warnings or progress
bars to the same stream.
"""
import json
import time

from transformers import TrainerCallback

EVENT_PREFIX = "FT_EVENT "


def emit(event: str, **fields) -> None:
    payload = {"event": event, "ts": time.time(), **fields}
    print(EVENT_PREFIX + json.dumps(payload), flush=True)


class StreamingCallback(TrainerCallback):
    def on_train_begin(self, args, state, control, **kwargs):
        emit("train_begin", total_steps=state.max_steps)

    def on_log(self, args, state, control, logs=None, **kwargs):
        if not logs:
            return
        if "loss" in logs:
            emit(
                "log",
                step=state.global_step,
                epoch=logs.get("epoch", state.epoch),
                loss=logs.get("loss"),
                learning_rate=logs.get("learning_rate"),
                grad_norm=logs.get("grad_norm"),
            )
        if "eval_loss" in logs:
            emit(
                "eval",
                step=state.global_step,
                epoch=logs.get("epoch", state.epoch),
                eval_loss=logs.get("eval_loss"),
            )

    def on_save(self, args, state, control, **kwargs):
        emit("checkpoint", step=state.global_step)

    def on_train_end(self, args, state, control, **kwargs):
        emit("train_end", step=state.global_step)
