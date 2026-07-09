#!/usr/bin/env bash
# scripts/models.sh — model weight management, decoupled from container start
# so `./llmstack up` never blocks on a multi-GB download.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib.sh
source "$SCRIPT_DIR/lib.sh"

MODELS_DIR_DEFAULT="$ROOT_DIR/data/models"

usage() {
    cat <<'EOF'
Usage: scripts/models.sh <subcommand> [args]

  pull <preset-id>        Download weights for a preset (e.g. qwen/qwen3-32b)
                           using huggingface-cli with resume support.
  pull-ollama <model>      docker compose exec ollama pull <model>
  list                     List presets under configs/models/ and enabled state
  rm <preset-id>           Remove a preset's cached weights
EOF
}

get_hf_repo() {
    local preset_id="$1"
    local preset_path="$ROOT_DIR/configs/models/${preset_id}.yaml"
    if [ ! -f "$preset_path" ]; then
        log_err "unknown preset: $preset_id (expected $preset_path)"
        exit 1
    fi
    "$PYTHON" -c "
import yaml
with open(r'$preset_path') as f:
    d = yaml.safe_load(f)
print(d['hf_repo'])
"
}

cmd_pull() {
    local preset_id="${1:?usage: models.sh pull <preset-id>}"
    require_cmd huggingface-cli
    load_env --optional
    local repo
    repo="$(get_hf_repo "$preset_id")"
    local target="${MODELS_DIR:-$MODELS_DIR_DEFAULT}"
    mkdir -p "$target"
    log_info "pulling $repo -> $target (resumable)"
    HF_HUB_ENABLE_HF_TRANSFER=1 huggingface-cli download "$repo" \
        --local-dir-use-symlinks False \
        ${HF_TOKEN:+--token "$HF_TOKEN"} \
        --cache-dir "$target"
    log_info "done: $repo"
}

cmd_pull_ollama() {
    local model="${1:?usage: models.sh pull-ollama <model>}"
    load_env
    ensure_rendered
    compose exec ollama ollama pull "$model"
}

cmd_list() {
    "$PYTHON" "$ROOT_DIR/scripts/_list_models.py" "$STACK_YAML"
}

cmd_rm() {
    local preset_id="${1:?usage: models.sh rm <preset-id>}"
    local repo
    repo="$(get_hf_repo "$preset_id")"
    local target="${MODELS_DIR:-$MODELS_DIR_DEFAULT}"
    local cache_name="models--$(echo "$repo" | tr '/' '--')"
    local path="$target/$cache_name"
    if [ -d "$path" ]; then
        read -r -p "Delete $path ? [y/N] " confirm
        if [[ "$confirm" =~ ^[Yy]$ ]]; then
            rm -rf "$path"
            log_info "removed $path"
        fi
    else
        log_warn "not found in cache: $path"
    fi
}

main() {
    if [ $# -eq 0 ]; then usage; exit 1; fi
    local sub="$1"; shift
    case "$sub" in
        pull) cmd_pull "$@" ;;
        pull-ollama) cmd_pull_ollama "$@" ;;
        list) cmd_list "$@" ;;
        rm) cmd_rm "$@" ;;
        *) usage; exit 1 ;;
    esac
}
main "$@"
