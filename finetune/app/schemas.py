import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")

# Mirrors app/training/train.py's DEFAULTS and MAX_LORA_RANK -- kept in sync
# by hand since this process and the training subprocess don't share a
# Python environment.
MAX_LORA_RANK = 32


class Hyperparameters(BaseModel):
    lora_r: int = Field(16, ge=1, le=MAX_LORA_RANK)
    lora_alpha: int = Field(32, ge=1, le=256)
    lora_dropout: float = Field(0.05, ge=0.0, le=0.5)
    target_modules: list[str] = Field(
        default_factory=lambda: [
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ]
    )
    learning_rate: float = Field(2e-4, gt=0, le=1e-2)
    lr_scheduler_type: str = "cosine"
    num_train_epochs: float = Field(3, gt=0, le=50)
    per_device_train_batch_size: int = Field(4, ge=1, le=64)
    gradient_accumulation_steps: int = Field(4, ge=1, le=128)
    max_seq_length: int = Field(2048, ge=128, le=8192)
    optim: str = "paged_adamw_8bit"
    bf16: bool = True
    gradient_checkpointing: bool = True
    warmup_ratio: float = Field(0.03, ge=0.0, le=0.5)
    logging_steps: int = Field(1, ge=1)
    save_steps: int = Field(50, ge=1)
    eval_steps: int = Field(50, ge=1)
    seed: int = 42


class DatasetRef(BaseModel):
    source: Literal["upload", "hf"]
    ref: str  # upload: upload_id returned by POST /datasets/upload; hf: a Hub dataset id
    split: str = "train"


class RunCreateRequest(BaseModel):
    name: str
    hf_token: Optional[str] = None  # per-run override; never persisted, see job_runner.py
    train_dataset: DatasetRef
    val_dataset: Optional[DatasetRef] = None
    hyperparameters: Hyperparameters = Field(default_factory=Hyperparameters)

    @field_validator("name")
    @classmethod
    def _name_is_safe_slug(cls, v: str) -> str:
        v = v.strip().lower()
        if not NAME_RE.match(v):
            raise ValueError(
                "name must be 2-48 lowercase alphanumeric/dash characters "
                "(it becomes the deployed model id: <prefix>+name)"
            )
        return v


class RunResponse(BaseModel):
    id: str
    name: str
    status: str
    base_model_id: str
    train_dataset_source: str
    train_dataset_ref: str
    val_dataset_source: Optional[str]
    val_dataset_ref: Optional[str]
    output_dir: Optional[str]
    error_message: Optional[str]
    deployed_model_name: Optional[str]
    created_at: float
    started_at: Optional[float]
    finished_at: Optional[float]


class MetricEvent(BaseModel):
    id: int
    run_id: str
    event: str
    step: Optional[int]
    epoch: Optional[float]
    payload: dict
    ts: float


class DatasetUploadResponse(BaseModel):
    upload_id: str
    num_examples: int
