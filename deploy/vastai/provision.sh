#!/usr/bin/env bash
# deploy/vastai/provision.sh — search Vast.ai's marketplace for a matching
# GPU offer and rent it, running the stack via an inner Docker daemon (same
# situation as RunPod — see deploy/vastai/README.md). Uses the `vastai` CLI.
#
# Prereq: pip install vastai
#
# Run this from your LOCAL clone (reads ../../stack.yaml + ../../.env). The
# instance clones its OWN fresh copy of the repo from REPO_URL; it never
# sees your local .env/stack.yaml (see README for the scp step).
set -euo pipefail

log_info() { echo -e "\033[0;32m[vastai]\033[0m $*"; }
log_warn() { echo -e "\033[0;33m[vastai]\033[0m $*" >&2; }
log_err()  { echo -e "\033[0;31m[vastai]\033[0m $*" >&2; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
STATE_DIR="$SCRIPT_DIR/.state"
mkdir -p "$STATE_DIR"

command -v vastai >/dev/null 2>&1 || { log_err "vastai CLI not found — install it with: pip install vastai"; exit 1; }

[ -f "$ROOT_DIR/.env" ] && { set -a; source "$ROOT_DIR/.env"; set +a; } || log_warn "$ROOT_DIR/.env not found"
: "${VASTAI_API_KEY:?set VASTAI_API_KEY in .env — https://cloud.vast.ai/account/}"
: "${REPO_URL:?set REPO_URL to this repos git URL, e.g. REPO_URL=https://github.com/you/llm-stack.git ./deploy/vastai/provision.sh}"

vastai set api-key "$VASTAI_API_KEY" >/dev/null

# NOTE: config is read via `mapfile -t ARR < <(python -c "...")` rather than
# `read -r ... <<EOF $(...) EOF` — nesting a multi-line python -c command
# substitution inside a heredoc body confuses bash's parser (see
# scripts/tls.sh for the same pattern used elsewhere in this repo).
PYTHON="$(command -v python3 || command -v python)"
mapfile -t _cloud_cfg < <("$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
c = load_stack(Path('$ROOT_DIR/stack.yaml')).deployment.cloud
print(c.instance_type or '<default>')
print(c.gpu_count)
print(c.region or '<default>')
print(c.disk_size_gb)
")
CFG_INSTANCE_TYPE="${_cloud_cfg[0]}"
CFG_GPU_COUNT="${_cloud_cfg[1]}"
CFG_REGION="${_cloud_cfg[2]}"
CFG_DISK_GB="${_cloud_cfg[3]}"

mapfile -t _ports_cfg < <("$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
cfg = load_stack(Path('$ROOT_DIR/stack.yaml'))
print(cfg.stack.http_port)
print(cfg.stack.https_port)
")
STACK_HTTP_PORT="${_ports_cfg[0]}"

if [ "$CFG_REGION" != "<default>" ]; then
    log_warn "deployment.cloud.region ($CFG_REGION) is ignored — Vast.ai offers are filtered by GPU/price, not region; add a 'geolocation=...' term to the search query below yourself if you need to pin one"
fi

# --- search parameters -------------------------------------------------------
# deployment.cloud.instance_type doubles as a Vast.ai gpu_name filter, e.g.
# "RTX_4090", "A100_SXM4", "H100_SXM" (Vast.ai's naming, underscores not
# spaces — see `vastai search offers --help` / the marketplace UI for exact
# names). VASTAI_MAX_PRICE is $/hr (their "dph_total" field).
VASTAI_GPU_NAME="${VASTAI_GPU_NAME:-$([ "$CFG_INSTANCE_TYPE" != "<default>" ] && echo "$CFG_INSTANCE_TYPE" || echo "RTX_4090")}"
VASTAI_NUM_GPUS="${VASTAI_NUM_GPUS:-$CFG_GPU_COUNT}"
VASTAI_MAX_PRICE="${VASTAI_MAX_PRICE:-1.50}"
VASTAI_IMAGE="${VASTAI_IMAGE:-nvidia/cuda:12.4.1-devel-ubuntu22.04}"
VASTAI_DISK_GB="${VASTAI_DISK_GB:-$CFG_DISK_GB}"

log_info "searching offers: gpu_name=$VASTAI_GPU_NAME num_gpus=$VASTAI_NUM_GPUS dph_total<=$VASTAI_MAX_PRICE disk_space>=$VASTAI_DISK_GB"
OFFERS_JSON="$(vastai search offers \
    "gpu_name=${VASTAI_GPU_NAME} num_gpus=${VASTAI_NUM_GPUS} dph_total<=${VASTAI_MAX_PRICE} disk_space>=${VASTAI_DISK_GB} rentable=true" \
    -o 'dph_total' --raw)"

OFFER_ID="$(echo "$OFFERS_JSON" | "$PYTHON" -c "
import json, sys
offers = json.load(sys.stdin)
if not offers:
    sys.exit(1)
print(offers[0]['id'])
" 2>/dev/null || true)"

if [ -z "${OFFER_ID:-}" ]; then
    log_err "no matching offers found — loosen VASTAI_MAX_PRICE/VASTAI_GPU_NAME/VASTAI_NUM_GPUS and try again"
    exit 1
fi
log_info "cheapest matching offer: $OFFER_ID"

if [ -f "$STATE_DIR/instance_id" ]; then
    log_info "found existing instance id in $STATE_DIR/instance_id — skipping create (delete that file, or run teardown.sh, to force a new instance)"
    INSTANCE_ID="$(cat "$STATE_DIR/instance_id")"
else
    RENDERED_ONSTART="$(mktemp)"
    trap 'rm -f "$RENDERED_ONSTART"' EXIT
    sed "s#__REPO_URL__#${REPO_URL}#g" "$SCRIPT_DIR/onstart.sh" > "$RENDERED_ONSTART"

    log_info "creating instance from offer $OFFER_ID (image=$VASTAI_IMAGE, disk=${VASTAI_DISK_GB}GB)"
    CREATE_JSON="$(vastai create instance "$OFFER_ID" \
        --image "$VASTAI_IMAGE" \
        --disk "$VASTAI_DISK_GB" \
        --onstart "$RENDERED_ONSTART" \
        --ssh --direct \
        --label llm-stack \
        --raw)"
    echo "$CREATE_JSON"
    INSTANCE_ID="$(echo "$CREATE_JSON" | "$PYTHON" -c "import json,sys; d=json.load(sys.stdin); print(d.get('new_contract') or d.get('id') or '')" 2>/dev/null || true)"
fi

if [ -z "${INSTANCE_ID:-}" ]; then
    log_err "could not determine instance id from the create response above"
    exit 1
fi

echo "$INSTANCE_ID" > "$STATE_DIR/instance_id"
log_info "instance created/found: $INSTANCE_ID"

cat <<EOF

============================================================
Instance: $INSTANCE_ID (offer $OFFER_ID)
============================================================

onstart is running in the background (installing/starting an inner dockerd,
cloning $REPO_URL). Give it a few minutes, then:

  1. Check status and get the actual SSH host/port (Vast.ai remaps ports —
     don't assume 22/your stack ports are what's exposed publicly):
       vastai show instance $INSTANCE_ID

  2. Copy your local secrets up using the ssh_host/ssh_port from step 1:
       scp -P <ssh-port> $ROOT_DIR/.env $ROOT_DIR/stack.yaml \\
           root@<ssh-host>:/workspace/llm-stack/

  3. SSH in and bring the stack up:
       ssh -p <ssh-port> root@<ssh-host>
       cd /workspace/llm-stack
       ./llmstack preflight && ./llmstack render && ./llmstack up
       ./llmstack test

  4. Vast.ai maps your requested port ($STACK_HTTP_PORT) to a random public
     port on the host (check the mapping in 'vastai show instance'). Set
     stack.yaml's stack.domain to <ssh-host> and stack.tls.mode to 'off',
     and tell clients to hit http://<host>:<mapped-port> — or use the
     mapped port directly in place of stack.https_port if you'd rather keep
     TLS inside the stack (Vast.ai doesn't terminate TLS for you the way
     RunPod's proxy does).

Instance id saved to $STATE_DIR/instance_id for './deploy/vastai/teardown.sh'.
EOF
