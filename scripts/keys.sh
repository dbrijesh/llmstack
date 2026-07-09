#!/usr/bin/env bash
# scripts/keys.sh — thin wrapper around the LiteLLM key-management API.
# LiteLLM is not exposed on the host (nginx is the only host-facing service),
# so requests are executed from inside the litellm container itself.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib.sh
source "$SCRIPT_DIR/lib.sh"

usage() {
    cat <<'EOF'
Usage: scripts/keys.sh create --team <name> --budget <usd> [--models a,b,...] [--rpm N] [--tpm N]
       scripts/keys.sh list
       scripts/keys.sh revoke <key>

Creates/lists/revokes LiteLLM virtual keys via the proxy's admin API. Requires
LITELLM_MASTER_KEY in .env and the gateway profile to be up.
EOF
}

cmd_create() {
    local team="" budget="" models="[]" rpm="" tpm=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --team) team="$2"; shift 2 ;;
            --budget) budget="$2"; shift 2 ;;
            --models) models="$(python3 -c "import sys,json; print(json.dumps(sys.argv[1].split(',')))" "$2")"; shift 2 ;;
            --rpm) rpm="$2"; shift 2 ;;
            --tpm) tpm="$2"; shift 2 ;;
            *) log_err "unknown flag: $1"; usage; exit 1 ;;
        esac
    done
    if [ -z "$team" ] || [ -z "$budget" ]; then
        log_err "--team and --budget are required"
        usage; exit 1
    fi
    load_env
    ensure_rendered

    local payload
    payload="$("$PYTHON" -c "
import json
d = {'team_id': '$team', 'max_budget': float('$budget'), 'models': $models}
if '$rpm': d['rpm_limit'] = int('$rpm')
if '$tpm': d['tpm_limit'] = int('$tpm')
print(json.dumps(d))
")"

    log_info "creating key for team '$team' (budget \$$budget)"
    compose exec -T litellm python3 -c "
import json, os, urllib.request
req = urllib.request.Request(
    'http://localhost:4000/key/generate',
    data=json.dumps($payload).encode(),
    headers={'Authorization': f\"Bearer {os.environ['LITELLM_MASTER_KEY']}\", 'Content-Type': 'application/json'},
    method='POST',
)
with urllib.request.urlopen(req) as resp:
    print(resp.read().decode())
"
}

cmd_list() {
    load_env
    ensure_rendered
    compose exec -T litellm python3 -c "
import os, urllib.request
req = urllib.request.Request(
    'http://localhost:4000/key/list',
    headers={'Authorization': f\"Bearer {os.environ['LITELLM_MASTER_KEY']}\"},
)
with urllib.request.urlopen(req) as resp:
    print(resp.read().decode())
"
}

cmd_revoke() {
    local key="${1:?usage: keys.sh revoke <key>}"
    load_env
    ensure_rendered
    compose exec -T litellm python3 -c "
import json, os, urllib.request
req = urllib.request.Request(
    'http://localhost:4000/key/delete',
    data=json.dumps({'keys': ['$key']}).encode(),
    headers={'Authorization': f\"Bearer {os.environ['LITELLM_MASTER_KEY']}\", 'Content-Type': 'application/json'},
    method='POST',
)
with urllib.request.urlopen(req) as resp:
    print(resp.read().decode())
"
}

main() {
    if [ $# -eq 0 ]; then usage; exit 1; fi
    local sub="$1"; shift
    case "$sub" in
        create) cmd_create "$@" ;;
        list) cmd_list "$@" ;;
        revoke) cmd_revoke "$@" ;;
        *) usage; exit 1 ;;
    esac
}
main "$@"
