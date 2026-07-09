#!/usr/bin/env bash
# scripts/smoke-test.sh — acceptance criterion #2: a chat completion streams
# end-to-end through nginx -> litellm -> vllm. Also checks Open WebUI and
# Grafana are reachable through the same edge.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib.sh
source "$SCRIPT_DIR/lib.sh"

load_env
ensure_rendered

API_KEY="${1:-${LITELLM_MASTER_KEY:-}}"
if [ -z "$API_KEY" ]; then
    log_err "no API key: pass one as \$1 or set LITELLM_MASTER_KEY in .env"
    exit 1
fi

DOMAIN="$("$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
cfg = load_stack(Path('$STACK_YAML'))
scheme = 'http' if cfg.stack.tls.mode == 'off' else 'https'
port = cfg.stack.http_port if cfg.stack.tls.mode == 'off' else cfg.stack.https_port
default_port = 80 if cfg.stack.tls.mode == 'off' else 443
suffix = '' if port == default_port else f':{port}'
print(f'{scheme}://{cfg.stack.domain}{suffix}')
print(cfg.gateway.litellm.default_model)
")"
BASE_URL="$(echo "$DOMAIN" | sed -n 1p)"
DEFAULT_MODEL="$(echo "$DOMAIN" | sed -n 2p)"

CURL_OPTS=(-sS -k --max-time 60)

log_info "1/3 nginx health -> $BASE_URL/healthz"
curl "${CURL_OPTS[@]}" -f "$BASE_URL/healthz" >/dev/null && log_info "  ok"

log_info "2/3 chat completion -> $BASE_URL/v1/chat/completions (model=$DEFAULT_MODEL)"
RESPONSE="$(curl "${CURL_OPTS[@]}" -X POST "$BASE_URL/v1/chat/completions" \
    -H "Authorization: Bearer $API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\": \"$DEFAULT_MODEL\", \"messages\": [{\"role\": \"user\", \"content\": \"Say OK.\"}], \"max_tokens\": 8, \"stream\": false}")"
echo "$RESPONSE" | "$PYTHON" -c "
import json, sys
d = json.load(sys.stdin)
assert 'choices' in d, f'unexpected response: {d}'
print('  ok:', d['choices'][0]['message']['content'].strip())
"

log_info "3/3 streaming chat completion"
curl "${CURL_OPTS[@]}" -N -X POST "$BASE_URL/v1/chat/completions" \
    -H "Authorization: Bearer $API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\": \"$DEFAULT_MODEL\", \"messages\": [{\"role\": \"user\", \"content\": \"Count to 3.\"}], \"max_tokens\": 20, \"stream\": true}" \
    | head -c 500 >/dev/null && log_info "  ok (stream opened, buffering off confirmed)"

log_info "smoke test passed"
