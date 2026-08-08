"""Normalizes both upload and Hugging-Face-dataset-id inputs down to a
canonical `{"messages": [...]}` JSONL file on local disk, so
app/training/train.py has exactly one input format to deal with (see its
module docstring) and training data always goes through the base model's
own chat template.

Recognizes three common shapes per example, in this priority order:
  1. {"messages": [{"role": ..., "content": ...}, ...]}   -- used as-is
  2. {"prompt": str, "response"|"completion": str}         -> user/assistant
  3. {"instruction": str, "output": str, "input": str?}     -> Alpaca-style

Anything else raises ValueError with the offending line/row content so the
caller can surface a useful 400 to the UI, rather than training silently on
garbage.
"""
import json
from pathlib import Path
from typing import Any, Optional

from datasets import load_dataset


class DatasetFormatError(ValueError):
    pass


def normalize_example(obj: dict[str, Any]) -> dict:
    if "messages" in obj and isinstance(obj["messages"], list):
        return {"messages": obj["messages"]}

    if "prompt" in obj and ("response" in obj or "completion" in obj):
        answer = obj.get("response", obj.get("completion"))
        return {
            "messages": [
                {"role": "user", "content": obj["prompt"]},
                {"role": "assistant", "content": answer},
            ]
        }

    if "instruction" in obj and "output" in obj:
        user_content = obj["instruction"]
        if obj.get("input"):
            user_content = f"{user_content}\n\n{obj['input']}"
        return {
            "messages": [
                {"role": "user", "content": user_content},
                {"role": "assistant", "content": obj["output"]},
            ]
        }

    raise DatasetFormatError(
        "unrecognized example shape -- expected one of: "
        '{"messages": [...]}, {"prompt", "response"|"completion"}, '
        f'{{"instruction", "output"}}. Got keys: {sorted(obj.keys())}'
    )


def validate_and_save_upload(raw: bytes, dest_path: Path) -> int:
    """Parses an uploaded JSONL blob, normalizes every line, and writes the
    canonical messages-format JSONL to dest_path. Returns the example count.
    Raises DatasetFormatError on the first bad line (with its line number)."""
    lines_out = []
    for i, raw_line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetFormatError(f"line {i}: invalid JSON ({exc})") from exc
        try:
            normalized = normalize_example(obj)
        except DatasetFormatError as exc:
            raise DatasetFormatError(f"line {i}: {exc}") from exc
        lines_out.append(json.dumps(normalized))

    if not lines_out:
        raise DatasetFormatError("upload contained no non-empty lines")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text("\n".join(lines_out) + "\n")
    return len(lines_out)


def materialize_hf_dataset(
    hf_id: str, split: str, dest_path: Path, hf_token: Optional[str]
) -> int:
    """Downloads a Hugging Face Hub dataset and writes it out as canonical
    messages-format JSONL at dest_path. Returns the example count."""
    ds = load_dataset(hf_id, split=split, token=hf_token or None)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with dest_path.open("w") as f:
        for row in ds:
            normalized = normalize_example(dict(row))
            f.write(json.dumps(normalized) + "\n")
            count += 1
    if count == 0:
        raise DatasetFormatError(f"HF dataset {hf_id!r} split {split!r} is empty")
    return count
