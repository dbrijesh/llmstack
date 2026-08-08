"""Standalone QLoRA fine-tuning script.

Runs independently of the FastAPI app — app/job_runner.py (Phase 4) invokes
it as a subprocess:

    python -m app.training.train --config /data/db/runs/<run_id>/run.json

so a training crash or GPU OOM can't take the API process down with it, and
the GPU is guaranteed to be released the moment the subprocess exits (no
lingering CUDA context inside a long-lived server process).

Progress is reported as FT_EVENT JSON lines on stdout (see callbacks.py) —
job_runner.py parses these to persist metrics to SQLite and stream them to
the frontend over SSE.

The Hugging Face token is read only from the HF_TOKEN env var, never from
the config file or a CLI arg, so it never lands in run.json on disk, in
shell history, or in `docker inspect`/process-list output.

Input dataset format: JSONL with one `messages` column per line (a list of
{"role": ..., "content": ...} dicts) — already normalized from either an
upload or an HF Hub dataset id by the caller (app/routers/datasets.py,
Phase 4). This script owns rendering those messages through the base
model's own tokenizer/chat template, so the training format matches the
serving format exactly.
"""
import argparse
import json
import os
import sys
import traceback
from pathlib import Path

import torch
from datasets import load_dataset
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from trl import SFTConfig, SFTTrainer

from app.training.callbacks import StreamingCallback, emit

DEFAULT_TARGET_MODULES = [
    "q_proj", "k_proj", "v_proj", "o_proj",
    "gate_proj", "up_proj", "down_proj",
]

# Feasibility-check defaults for a ~4B model QLoRA run on a single L40S —
# see docs/plan / CLAUDE.md for the VRAM math behind these numbers.
DEFAULTS = {
    "lora_r": 16,
    "lora_alpha": 32,
    "lora_dropout": 0.05,
    "target_modules": DEFAULT_TARGET_MODULES,
    "learning_rate": 2e-4,
    "lr_scheduler_type": "cosine",
    "num_train_epochs": 3,
    "per_device_train_batch_size": 4,
    "gradient_accumulation_steps": 4,
    "max_seq_length": 2048,
    "optim": "paged_adamw_8bit",
    "bf16": True,
    "gradient_checkpointing": True,
    "warmup_ratio": 0.03,
    "logging_steps": 1,
    "save_steps": 50,
    "eval_steps": 50,
    "seed": 42,
}

# --max-lora-rank 32 is baked into the base model's vLLM command (see
# scripts/render.py::_vllm_command) — an adapter trained with a higher rank
# can be saved to disk but vLLM will reject it at hot-load time. Lowered from
# 64: at max_loras=4/rank=64, vLLM's fused-MoE LoRA weight buffers alone
# OOM'd this model on a single 44.39 GiB GPU shared with bge-m3 (see
# render.py's comment for the full root cause).
MAX_LORA_RANK = 32


def load_config(path: Path) -> dict:
    cfg = json.loads(path.read_text())
    hp = {**DEFAULTS, **(cfg.get("hyperparameters") or {})}
    if hp["lora_r"] > MAX_LORA_RANK:
        raise ValueError(
            f"hyperparameters.lora_r={hp['lora_r']} exceeds the base model's "
            f"--max-lora-rank {MAX_LORA_RANK} (scripts/render.py) — the adapter "
            "would train fine but fail to hot-load into vLLM afterward."
        )
    cfg["hyperparameters"] = hp
    return cfg


def build_dataset(path: str, tokenizer):
    ds = load_dataset("json", data_files=path, split="train")

    def to_text(example):
        return {"text": tokenizer.apply_chat_template(example["messages"], tokenize=False)}

    return ds.map(to_text, remove_columns=ds.column_names)


def main(config_path: Path) -> None:
    cfg = load_config(config_path)
    hp = cfg["hyperparameters"]
    hf_repo = cfg["base_model_hf_repo"]
    # output_dir: Trainer's own periodic step checkpoints (scratch space,
    # never read by anything outside this subprocess). final_adapter_dir:
    # where the finished adapter actually gets saved -- this is the path
    # job_runner.py hot-loads into vLLM afterward (via a *different* mount
    # point than this container sees, see app/job_runner.py::_deploy), kept
    # separate from output_dir so the vLLM-mounted adapters directory never
    # fills up with intermediate checkpoint-N/ clutter.
    output_dir = cfg["output_dir"]
    final_adapter_dir = cfg["final_adapter_dir"]
    hf_token = os.environ.get("HF_TOKEN") or None

    emit("stage", stage="loading_tokenizer")
    tokenizer = AutoTokenizer.from_pretrained(hf_repo, token=hf_token)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    emit("stage", stage="loading_dataset")
    train_ds = build_dataset(cfg["train_dataset_path"], tokenizer)
    eval_ds = (
        build_dataset(cfg["val_dataset_path"], tokenizer)
        if cfg.get("val_dataset_path")
        else None
    )

    emit(
        "stage",
        stage="loading_base_model",
        train_examples=len(train_ds),
        eval_examples=len(eval_ds) if eval_ds is not None else 0,
    )
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    model = AutoModelForCausalLM.from_pretrained(
        hf_repo,
        quantization_config=bnb_config,
        device_map={"": 0},
        token=hf_token,
    )
    model = prepare_model_for_kbit_training(
        model, use_gradient_checkpointing=hp["gradient_checkpointing"]
    )

    lora_config = LoraConfig(
        r=hp["lora_r"],
        lora_alpha=hp["lora_alpha"],
        lora_dropout=hp["lora_dropout"],
        target_modules=hp["target_modules"],
        bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora_config)

    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    emit("stage", stage="training", trainable_params=trainable)

    sft_config = SFTConfig(
        output_dir=output_dir,
        num_train_epochs=hp["num_train_epochs"],
        per_device_train_batch_size=hp["per_device_train_batch_size"],
        gradient_accumulation_steps=hp["gradient_accumulation_steps"],
        learning_rate=hp["learning_rate"],
        lr_scheduler_type=hp["lr_scheduler_type"],
        warmup_ratio=hp["warmup_ratio"],
        optim=hp["optim"],
        bf16=hp["bf16"],
        gradient_checkpointing=hp["gradient_checkpointing"],
        max_length=hp["max_seq_length"],
        logging_steps=hp["logging_steps"],
        save_strategy="steps",
        save_steps=hp["save_steps"],
        save_total_limit=2,
        eval_strategy="steps" if eval_ds is not None else "no",
        eval_steps=hp["eval_steps"] if eval_ds is not None else None,
        seed=hp["seed"],
        report_to=[],
        dataset_text_field="text",
        packing=False,
        logging_strategy="steps",
        # tqdm writes bare '\r'-separated progress redraws (no '\n') onto
        # the same stdout stream our FT_EVENT JSON lines are printed to.
        # job_runner.py's subprocess reader is strictly newline-delimited,
        # so a tqdm redraw sitting in the buffer ahead of our next print()
        # gets prepended onto that line, and a line starting with tqdm text
        # instead of "FT_EVENT " silently falls through to the generic
        # (previously invisible, see main.py's logging fix) passthrough
        # logger instead of being parsed -- the likely cause of an entire
        # run's worth of per-step "log" events going missing. Disabled since
        # FT_EVENT lines are this subprocess's only real progress signal.
        disable_tqdm=True,
    )

    trainer = SFTTrainer(
        model=model,
        args=sft_config,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        processing_class=tokenizer,  # trl >=0.13 renamed SFTTrainer's tokenizer= kwarg to this
        callbacks=[StreamingCallback()],
    )

    trainer.train()

    emit("stage", stage="saving_adapter")
    trainer.save_model(final_adapter_dir)
    tokenizer.save_pretrained(final_adapter_dir)

    # NOT "done" -- job_runner._run_inner's own pipeline-terminal "done" event
    # (with deployed_model_name) fires much later, after resuming_inference +
    # deploying. app/routers/stream.py's SSE loop treats any "done"/"error"/
    # "cancelled" event as terminal and closes the stream -- naming this one
    # "done" too made the SSE connection (and the frontend listening on it)
    # shut down the moment the training subprocess finished, well before the
    # run was actually done.
    emit("adapter_saved", output_dir=final_adapter_dir)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="Path to a run.json config file")
    args = parser.parse_args()
    try:
        main(args.config)
    except Exception as exc:  # noqa: BLE001 - must surface as a clean FT_EVENT, not a bare traceback the job runner can't parse
        emit("error", message=str(exc), traceback=traceback.format_exc())
        sys.exit(1)
