#!/usr/bin/env bash
# Shared shell helpers, sourced by llmstack and scripts/*.sh.
# Every script that sources this gets: $ROOT_DIR, $PYTHON, coloured logging,
# .env loaded into the environment, and the compose() wrapper.
set -euo pipefail

# Resolve repo root regardless of where this file is sourced from.
LIB_SH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$LIB_SH_DIR/.." && pwd)"

COLOR_RED=$'\033[0;31m'; COLOR_YEL=$'\033[0;33m'; COLOR_GRN=$'\033[0;32m'; COLOR_OFF=$'\033[0m'
log_info() { echo "${COLOR_GRN}[llmstack]${COLOR_OFF} $*"; }
log_warn() { echo "${COLOR_YEL}[llmstack]${COLOR_OFF} $*" >&2; }
log_err()  { echo "${COLOR_RED}[llmstack]${COLOR_OFF} $*" >&2; }

require_cmd() {
    if ! command -v "$1" >/dev/null 2>&1; then
        log_err "required command not found: $1"
        exit 1
    fi
}

# Prefer the project venv if scripts/render.py's deps were installed there.
if [ -x "$ROOT_DIR/.venv/bin/python" ]; then
    PYTHON="$ROOT_DIR/.venv/bin/python"
elif [ -x "$ROOT_DIR/.venv/Scripts/python.exe" ]; then
    PYTHON="$ROOT_DIR/.venv/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON="python3"
else
    PYTHON="python"
fi

load_env() {
    if [ -f "$ROOT_DIR/.env" ]; then
        set -a
        # shellcheck disable=SC1091
        source "$ROOT_DIR/.env"
        set +a
    elif [ "${1:-}" != "--optional" ]; then
        log_err ".env not found at $ROOT_DIR/.env — copy .env.example and fill it in"
        exit 1
    fi
}

require_docker() {
    require_cmd docker
    if ! docker compose version >/dev/null 2>&1; then
        log_err "docker compose (v2 plugin) not found — see docs/QUICKSTART.md"
        exit 1
    fi
}

# Wrapper so every caller resolves paths/profiles the same way. Two env
# files are loaded (requires Docker Compose v2.24+): versions.env (pinned
# image tags, checked into git) and .env (secrets, gitignored). Later
# --env-file values win on conflicts, but the two files don't overlap keys.
compose() {
    require_docker
    docker compose \
        --project-directory "$ROOT_DIR" \
        -f "$ROOT_DIR/generated/docker-compose.yaml" \
        --env-file "$ROOT_DIR/versions.env" \
        --env-file "$ROOT_DIR/.env" \
        "$@"
}

STACK_YAML="${STACK_YAML:-$ROOT_DIR/stack.yaml}"

ensure_rendered() {
    if [ ! -f "$ROOT_DIR/generated/docker-compose.yaml" ] || [ "$STACK_YAML" -nt "$ROOT_DIR/generated/docker-compose.yaml" ]; then
        log_warn "generated/ is missing or stale — rendering first"
        "$PYTHON" "$ROOT_DIR/scripts/render.py" "$STACK_YAML"
    fi
}

# All active profiles for the currently-rendered config, as --profile flags.
active_profiles() {
    "$PYTHON" "$ROOT_DIR/scripts/_active_profiles.py" "$STACK_YAML"
}
