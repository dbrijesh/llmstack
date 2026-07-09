#!/usr/bin/env bash
# deploy/vastai/teardown.sh — destroys the instance recorded in
# .state/instance_id (from the last provision.sh run), or one passed
# explicitly as $1.
set -euo pipefail

log_info() { echo -e "\033[0;32m[vastai]\033[0m $*"; }
log_err()  { echo -e "\033[0;31m[vastai]\033[0m $*" >&2; }

command -v vastai >/dev/null 2>&1 || { log_err "vastai CLI not found — install it with: pip install vastai"; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
STATE_DIR="$SCRIPT_DIR/.state"
[ -f "$ROOT_DIR/.env" ] && { set -a; source "$ROOT_DIR/.env"; set +a; }
: "${VASTAI_API_KEY:?set VASTAI_API_KEY in .env}"
vastai set api-key "$VASTAI_API_KEY" >/dev/null

INSTANCE_ID="${1:-}"
if [ -z "$INSTANCE_ID" ]; then
    [ -f "$STATE_DIR/instance_id" ] || { log_err "no instance id given and no $STATE_DIR/instance_id on record — pass one: teardown.sh <instance-id>"; exit 1; }
    INSTANCE_ID="$(cat "$STATE_DIR/instance_id")"
fi

echo "This will permanently destroy Vast.ai instance $INSTANCE_ID and its disk."
read -r -p "Type 'yes' to confirm: " confirm
[ "$confirm" = "yes" ] || { log_err "aborting"; exit 1; }

vastai destroy instance "$INSTANCE_ID"
rm -f "$STATE_DIR/instance_id"
log_info "instance $INSTANCE_ID destroyed"
