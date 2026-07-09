#!/usr/bin/env bash
# deploy/runpod/teardown.sh — terminates the pod recorded in .state/pod_id
# (from the last provision.sh run), or one passed explicitly as $1.
set -euo pipefail

log_info() { echo -e "\033[0;32m[runpod]\033[0m $*"; }
log_err()  { echo -e "\033[0;31m[runpod]\033[0m $*" >&2; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
STATE_DIR="$SCRIPT_DIR/.state"
[ -f "$ROOT_DIR/.env" ] && { set -a; source "$ROOT_DIR/.env"; set +a; }
: "${RUNPOD_API_KEY:?set RUNPOD_API_KEY in .env}"

POD_ID="${1:-}"
if [ -z "$POD_ID" ]; then
    [ -f "$STATE_DIR/pod_id" ] || { log_err "no pod id given and no $STATE_DIR/pod_id on record — pass one: teardown.sh <pod-id>"; exit 1; }
    POD_ID="$(cat "$STATE_DIR/pod_id")"
fi

echo "This will permanently terminate RunPod pod $POD_ID (and its container disk;"
echo "a Network Volume, if you used one, survives pod termination)."
read -r -p "Type 'yes' to confirm: " confirm
[ "$confirm" = "yes" ] || { log_err "aborting"; exit 1; }

if command -v runpodctl >/dev/null 2>&1; then
    runpodctl config --apiKey "$RUNPOD_API_KEY" >/dev/null
    runpodctl remove pod "$POD_ID"
else
    curl -sS -X DELETE "https://rest.runpod.io/v1/pods/$POD_ID" \
        -H "Authorization: Bearer $RUNPOD_API_KEY"
    echo
fi

rm -f "$STATE_DIR/pod_id"
log_info "pod $POD_ID terminated"
