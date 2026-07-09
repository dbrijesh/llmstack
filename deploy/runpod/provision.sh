#!/usr/bin/env bash
# deploy/runpod/provision.sh — launch a GPU pod on RunPod running Docker
# (via Docker-in-Docker inside the pod) so the same compose stack runs
# unmodified. Prefers `runpodctl` if installed, otherwise falls back to
# RunPod's REST API (https://rest.runpod.io/v1) with curl.
#
# RunPod pods ARE containers, so "get me Docker + NVIDIA runtime" here means
# starting an inner dockerd inside the pod (see onstart.sh) rather than
# provisioning a bare VM — this is the realistic shape of a RunPod
# deployment, not a full VM like Azure/AWS. Read deploy/runpod/README.md for
# the caveats (proxy-only networking, network volume for model persistence).
#
# Run this from your LOCAL clone (reads ../../stack.yaml + ../../.env). The
# pod clones its OWN fresh copy of the repo from REPO_URL; it never sees
# your local .env/stack.yaml (see README for the scp/runpodctl-send step).
set -euo pipefail

log_info() { echo -e "\033[0;32m[runpod]\033[0m $*"; }
log_warn() { echo -e "\033[0;33m[runpod]\033[0m $*" >&2; }
log_err()  { echo -e "\033[0;31m[runpod]\033[0m $*" >&2; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
STATE_DIR="$SCRIPT_DIR/.state"
mkdir -p "$STATE_DIR"

[ -f "$ROOT_DIR/.env" ] && { set -a; source "$ROOT_DIR/.env"; set +a; } || log_warn "$ROOT_DIR/.env not found"
: "${RUNPOD_API_KEY:?set RUNPOD_API_KEY in .env — https://www.runpod.io/console/user/settings}"
: "${REPO_URL:?set REPO_URL to this repos git URL, e.g. REPO_URL=https://github.com/you/llm-stack.git ./deploy/runpod/provision.sh}"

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
    log_warn "deployment.cloud.region ($CFG_REGION) is ignored — RunPod doesn't let you pin a region directly, only a datacenter via --gpuType search; see README"
fi

# --- tunables ------------------------------------------------------------
POD_NAME="${RUNPOD_POD_NAME:-llm-stack}"
# deployment.cloud.instance_type doubles as the RunPod GPU type name here
# (e.g. "NVIDIA A100 80GB PCIe", "NVIDIA RTX A6000") — RunPod has no notion
# of an "instance type" beyond GPU type + count. See `runpodctl get gpu` or
# https://www.runpod.io/console/gpu-cloud for exact names.
RUNPOD_GPU_TYPE="${RUNPOD_GPU_TYPE:-$([ "$CFG_INSTANCE_TYPE" != "<default>" ] && echo "$CFG_INSTANCE_TYPE" || echo "NVIDIA A100 80GB PCIe")}"
RUNPOD_GPU_COUNT="${RUNPOD_GPU_COUNT:-$CFG_GPU_COUNT}"
RUNPOD_IMAGE="${RUNPOD_IMAGE:-runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04}"
RUNPOD_CONTAINER_DISK_GB="${RUNPOD_CONTAINER_DISK_GB:-50}"
RUNPOD_VOLUME_GB="${RUNPOD_VOLUME_GB:-$CFG_DISK_GB}"
RUNPOD_VOLUME_PATH="${RUNPOD_VOLUME_PATH:-/workspace}"
RUNPOD_CLOUD_TYPE="${RUNPOD_CLOUD_TYPE:-SECURE}"

log_info "gpu type       : $RUNPOD_GPU_TYPE x$RUNPOD_GPU_COUNT"
log_info "image          : $RUNPOD_IMAGE"
log_info "container disk : ${RUNPOD_CONTAINER_DISK_GB}GB, volume: ${RUNPOD_VOLUME_GB}GB @ $RUNPOD_VOLUME_PATH"
log_info "exposed ports  : 22/tcp, ${STACK_HTTP_PORT}/http (via RunPod's proxy — see README about TLS)"
log_warn "set stack.yaml's stack.tls.mode to 'off' or 'byo' — RunPod's proxy terminates TLS itself, nginx doesn't need to"

# --- render onstart.sh with REPO_URL, then base64 it so it survives being
# passed through --env/JSON without quoting headaches -----------------------
RENDERED_ONSTART="$(mktemp)"
trap 'rm -f "$RENDERED_ONSTART"' EXIT
sed "s#__REPO_URL__#${REPO_URL}#g" "$SCRIPT_DIR/onstart.sh" > "$RENDERED_ONSTART"
ONSTART_B64="$(base64 -w0 "$RENDERED_ONSTART" 2>/dev/null || base64 "$RENDERED_ONSTART" | tr -d '\n')"

if [ -f "$STATE_DIR/pod_id" ]; then
    log_info "found existing pod id in $STATE_DIR/pod_id — skipping create (delete that file, or run teardown.sh, to force a new pod)"
    POD_ID="$(cat "$STATE_DIR/pod_id")"
elif command -v runpodctl >/dev/null 2>&1; then
    log_info "runpodctl found — using it"
    runpodctl config --apiKey "$RUNPOD_API_KEY" >/dev/null
    # NOTE: runpodctl's flags have changed across versions; verify with
    # `runpodctl create pod --help` if this errors, and adjust.
    CREATE_OUT="$(runpodctl create pod \
        --name "$POD_NAME" \
        --imageName "$RUNPOD_IMAGE" \
        --gpuType "$RUNPOD_GPU_TYPE" \
        --gpuCount "$RUNPOD_GPU_COUNT" \
        --containerDiskSize "$RUNPOD_CONTAINER_DISK_GB" \
        --volumeSize "$RUNPOD_VOLUME_GB" \
        --volumePath "$RUNPOD_VOLUME_PATH" \
        --ports "22/tcp,${STACK_HTTP_PORT}/http" \
        --env "RUNPOD_ONSTART_B64=$ONSTART_B64" \
        --args "bash -c 'echo \$RUNPOD_ONSTART_B64 | base64 -d | bash'")"
    echo "$CREATE_OUT"
    POD_ID="$(echo "$CREATE_OUT" | grep -oE 'pod "[a-zA-Z0-9]+"' | head -1 | tr -d '"' | awk '{print $2}')"
else
    log_warn "runpodctl not found — falling back to REST API (pip install runpodctl for a nicer CLI: pip install runpodctl)"
    RESPONSE="$(curl -sS -X POST "https://rest.runpod.io/v1/pods" \
        -H "Authorization: Bearer $RUNPOD_API_KEY" \
        -H "Content-Type: application/json" \
        -d "$("$PYTHON" -c "
import json
print(json.dumps({
    'name': '$POD_NAME',
    'imageName': '$RUNPOD_IMAGE',
    'gpuTypeIds': ['$RUNPOD_GPU_TYPE'],
    'gpuCount': $RUNPOD_GPU_COUNT,
    'cloudType': '$RUNPOD_CLOUD_TYPE',
    'containerDiskInGb': $RUNPOD_CONTAINER_DISK_GB,
    'volumeInGb': $RUNPOD_VOLUME_GB,
    'volumeMountPath': '$RUNPOD_VOLUME_PATH',
    'ports': ['22/tcp', '${STACK_HTTP_PORT}/http'],
    'env': {'RUNPOD_ONSTART_B64': '$ONSTART_B64'},
    'dockerStartCmd': ['bash', '-c', 'echo \$RUNPOD_ONSTART_B64 | base64 -d | bash'],
}))
")")"
    echo "$RESPONSE"
    POD_ID="$(echo "$RESPONSE" | "$PYTHON" -c "import json,sys; print(json.load(sys.stdin).get('id',''))" 2>/dev/null || true)"
fi

if [ -z "${POD_ID:-}" ]; then
    log_err "could not determine pod id from the create response above — check it for errors (quota, invalid gpuType, etc.)"
    exit 1
fi

echo "$POD_ID" > "$STATE_DIR/pod_id"
log_info "pod created: $POD_ID"

cat <<EOF

============================================================
Pod created: $POD_ID
============================================================

The onstart script is running in the background (installing/starting an
inner dockerd, cloning $REPO_URL). Check the RunPod console (or
'runpodctl get pod $POD_ID') for the pod's status and its SSH connection
details (proxy hostname/port, or direct TCP if your template supports it).

  1. Find the SSH connection info:
       runpodctl get pod $POD_ID
     (or the "Connect" button in the RunPod console)

  2. Copy your local secrets up (onstart deliberately never sees these):
       scp -P <ssh-port> $ROOT_DIR/.env $ROOT_DIR/stack.yaml \\
           root@<ssh-host>:/workspace/llm-stack/

  3. SSH in and bring the stack up:
       ssh -p <ssh-port> root@<ssh-host>
       cd /workspace/llm-stack
       ./llmstack preflight && ./llmstack render && ./llmstack up
       ./llmstack test

  4. Your API is reachable at RunPod's proxy URL, NOT stack.yaml's domain:
       https://${POD_ID}-${STACK_HTTP_PORT}.proxy.runpod.net
     Set stack.yaml's stack.domain to that host and stack.tls.mode to
     'off' (RunPod's proxy already terminates TLS) before rendering.

Pod id saved to $STATE_DIR/pod_id for './deploy/runpod/teardown.sh'.
EOF
