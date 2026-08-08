#!/usr/bin/env python3
"""Print the docker-compose --profile flags active for a given stack.yaml.
Internal helper used by scripts/lib.sh — not part of the public CLI surface."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema import load_stack  # noqa: E402

cfg = load_stack(Path(sys.argv[1]))
profiles = ["inference", "gateway", "observability"]
if cfg.ui.open_webui.enabled:
    profiles.append("ui")
if cfg.finetune.enabled:
    profiles.append("finetune")
if cfg.console.enabled:
    profiles.append("console")
print(" ".join(f"--profile {p}" for p in profiles))
