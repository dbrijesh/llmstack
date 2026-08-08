#!/usr/bin/env bash
# scripts/backup.sh backup|restore — covers Postgres (LiteLLM keys/spend,
# optionally Open WebUI), Grafana state, Open WebUI's own volume, and (if
# present) the fine-tuning job database. Bulk fine-tuning data — uploaded
# datasets, training checkpoints, saved adapters under data/finetune/{datasets,
# checkpoints,adapters}/ — is deliberately excluded by default: it can be
# large (multi-GB adapters/checkpoints) and datasets/adapters are usually
# reproducible from their original source (the uploaded file, the HF dataset
# id) or retrainable, unlike the job history/metrics in the sqlite db.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib.sh
source "$SCRIPT_DIR/lib.sh"

BACKUP_DIR_DEFAULT="$ROOT_DIR/backups"

usage() {
    cat <<'EOF'
Usage: scripts/backup.sh backup [--out DIR]
       scripts/backup.sh restore <archive.tar.gz>

`backup` pg_dumps Postgres and tars data/grafana + data/open-webui (+
data/finetune/db if present) into a single timestamped archive under
backups/ (or --out DIR). Bulk fine-tuning data (datasets/checkpoints/adapters)
is excluded by default -- back those up separately if you need them.
`restore` does the reverse: stops the gateway/observability/ui layers,
restores the dump + volumes, and leaves the stack down (run `./llmstack up`
after).
EOF
}

cmd_backup() {
    local out_dir="$BACKUP_DIR_DEFAULT"
    while [ $# -gt 0 ]; do
        case "$1" in
            --out) out_dir="$2"; shift 2 ;;
            *) log_err "unknown flag: $1"; usage; exit 1 ;;
        esac
    done
    load_env
    ensure_rendered
    mkdir -p "$out_dir"

    local ts work
    ts="$(date -u +%Y%m%dT%H%M%SZ)"
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT

    log_info "dumping postgres..."
    compose exec -T postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > "$work/postgres.sql"

    log_info "archiving grafana + open-webui state..."
    mkdir -p "$work/data"
    [ -d "$ROOT_DIR/data/grafana" ] && cp -a "$ROOT_DIR/data/grafana" "$work/data/grafana"
    [ -d "$ROOT_DIR/data/open-webui" ] && cp -a "$ROOT_DIR/data/open-webui" "$work/data/open-webui"
    if [ -d "$ROOT_DIR/data/finetune/db" ]; then
        log_info "archiving fine-tuning job database..."
        mkdir -p "$work/data/finetune"
        cp -a "$ROOT_DIR/data/finetune/db" "$work/data/finetune/db"
    fi
    cp "$ROOT_DIR/stack.yaml" "$work/stack.yaml"

    local archive="$out_dir/llmstack-backup-$ts.tar.gz"
    tar -czf "$archive" -C "$work" .
    log_info "backup written: $archive"
}

cmd_restore() {
    local archive="${1:?usage: backup.sh restore <archive.tar.gz>}"
    [ -f "$archive" ] || { log_err "not found: $archive"; exit 1; }
    load_env
    ensure_rendered

    local work
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT
    tar -xzf "$archive" -C "$work"

    log_warn "stopping gateway/observability/ui layers for a consistent restore"
    compose --profile gateway --profile observability --profile ui down

    log_info "starting postgres alone to restore into it..."
    compose up -d postgres
    compose exec -T postgres sh -c "until pg_isready -U $POSTGRES_USER; do sleep 1; done"
    log_info "restoring postgres dump..."
    compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
    compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" < "$work/postgres.sql"

    if [ -d "$work/data/grafana" ]; then
        rm -rf "$ROOT_DIR/data/grafana"
        cp -a "$work/data/grafana" "$ROOT_DIR/data/grafana"
        log_info "restored grafana state"
    fi
    if [ -d "$work/data/open-webui" ]; then
        rm -rf "$ROOT_DIR/data/open-webui"
        cp -a "$work/data/open-webui" "$ROOT_DIR/data/open-webui"
        log_info "restored open-webui state"
    fi
    if [ -d "$work/data/finetune/db" ]; then
        rm -rf "$ROOT_DIR/data/finetune/db"
        mkdir -p "$ROOT_DIR/data/finetune"
        cp -a "$work/data/finetune/db" "$ROOT_DIR/data/finetune/db"
        log_info "restored fine-tuning job database"
    fi

    log_info "restore complete. Run './llmstack up' to bring everything back."
}

main() {
    if [ $# -eq 0 ]; then usage; exit 1; fi
    local sub="$1"; shift
    case "$sub" in
        backup) cmd_backup "$@" ;;
        restore) cmd_restore "$@" ;;
        *) usage; exit 1 ;;
    esac
}
main "$@"
