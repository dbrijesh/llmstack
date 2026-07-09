#!/usr/bin/env bash
# deploy/onprem/install.sh — bare metal / on-prem is the simplest target:
# you already have the box and Docker+NVIDIA runtime are the only real
# prerequisites, so this is just preflight + render + up with a bit of
# friendly hand-holding first. Run this ON the target box, from a checkout
# of the repo (not from your local machine like the cloud provider scripts).
set -euo pipefail

log_info() { echo -e "\033[0;32m[onprem]\033[0m $*"; }
log_warn() { echo -e "\033[0;33m[onprem]\033[0m $*" >&2; }
log_err()  { echo -e "\033[0;31m[onprem]\033[0m $*" >&2; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

log_info "installing llm-stack on this machine from $ROOT_DIR"

# --- sanity: don't run as root, but do need docker-group/sudo access -------
if [ "$(id -u)" -eq 0 ]; then
    log_warn "running as root — fine for preflight's apt-get installs, but 'docker' commands ideally run as a non-root user in the 'docker' group day to day"
elif ! id -nG "$USER" 2>/dev/null | grep -qw docker && ! command -v sudo >/dev/null 2>&1; then
    log_err "you're not root, not in the 'docker' group, and 'sudo' isn't available — preflight won't be able to install anything"
    exit 1
fi

# --- sanity: .env / stack.yaml must exist before we do anything ------------
if [ ! -f "$ROOT_DIR/.env" ]; then
    log_err ".env not found at $ROOT_DIR/.env"
    log_err "  cp .env.example .env   # then fill in secrets"
    log_err "See docs/QUICKSTART.md for the full walkthrough."
    exit 1
fi

if [ ! -f "$ROOT_DIR/stack.yaml" ]; then
    log_err "stack.yaml not found at $ROOT_DIR/stack.yaml — this repo ships a default one; if you deleted it, restore it from git or see docs/QUICKSTART.md"
    exit 1
fi

log_info "found .env and stack.yaml — running preflight (installs Docker/NVIDIA toolkit if missing, asks before each install)"
"$ROOT_DIR/scripts/preflight.sh"

log_info "rendering generated/ from stack.yaml"
"$ROOT_DIR/llmstack" render

log_info "bringing the stack up"
"$ROOT_DIR/llmstack" up

log_info "done — run './llmstack status' to check health, './llmstack test' to smoke test"
