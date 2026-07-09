#!/usr/bin/env python3
"""List every model in stack.yaml with its enabled/disabled state and preset."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema import load_stack  # noqa: E402

cfg = load_stack(Path(sys.argv[1]))
if not cfg.models:
    print("(no models defined in stack.yaml)")
    raise SystemExit(0)

width = max(len(m.id) for m in cfg.models)
for m in cfg.models:
    state = "enabled " if m.enabled else "disabled"
    gpus = f"gpus={m.gpus}" if m.gpus else "gpus=[]"
    print(f"  {m.id:<{width}}  {state}  preset={m.preset:<30} {gpus}")
