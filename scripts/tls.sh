#!/usr/bin/env bash
# scripts/tls.sh — makes sure data/nginx/certs/{fullchain,privkey}.pem exist
# before nginx starts (it fails to boot at all otherwise). Called by
# `./llmstack up` automatically; safe to re-run.
#
# Chicken-and-egg note: Let's Encrypt needs nginx serving the ACME HTTP-01
# challenge on port 80, but nginx needs a cert to start at all (both the
# HTTPS server block AND the redirect block live in one nginx.conf). So we
# always bootstrap a self-signed cert first (mode-independent), bring nginx
# up on that, then swap in a real cert if mode is letsencrypt/byo and reload.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib.sh
source "$SCRIPT_DIR/lib.sh"

CERT_DIR="$ROOT_DIR/data/nginx/certs"

read_cfg() {
    "$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
cfg = load_stack(Path('$STACK_YAML')).stack
print(cfg.tls.mode)
print(cfg.domain)
print(cfg.tls.email or '')
print(cfg.tls.cert_path or '')
print(cfg.tls.key_path or '')
"
}

ensure_self_signed() {
    mkdir -p "$CERT_DIR"
    if [ -f "$CERT_DIR/fullchain.pem" ] && [ -f "$CERT_DIR/privkey.pem" ]; then
        return 0
    fi
    require_cmd openssl
    log_info "generating a bootstrap self-signed cert for $DOMAIN (nginx cannot start without one)"
    openssl req -x509 -nodes -newkey rsa:2048 \
        -keyout "$CERT_DIR/privkey.pem" \
        -out "$CERT_DIR/fullchain.pem" \
        -days 825 \
        -subj "/CN=$DOMAIN" \
        -addext "subjectAltName=DNS:$DOMAIN" 2>/dev/null
}

install_byo() {
    [ -n "$CERT_PATH" ] && [ -n "$KEY_PATH" ] || { log_err "tls.mode=byo but cert_path/key_path unset"; exit 1; }
    mkdir -p "$CERT_DIR"
    cp "$CERT_PATH" "$CERT_DIR/fullchain.pem"
    cp "$KEY_PATH" "$CERT_DIR/privkey.pem"
    log_info "installed BYO cert for $DOMAIN"
}

obtain_letsencrypt() {
    load_env
    ensure_rendered
    mkdir -p "$ROOT_DIR/data/nginx/acme-challenge"
    log_info "requesting Let's Encrypt cert for $DOMAIN via HTTP-01 (nginx must already be reachable on :80)"
    docker run --rm \
        -v "$ROOT_DIR/data/nginx/acme-challenge:/var/www/acme-challenge" \
        -v "$ROOT_DIR/data/nginx/letsencrypt:/etc/letsencrypt" \
        "${CERTBOT_IMAGE:-certbot/certbot:v3.1.0}" certonly \
        --webroot -w /var/www/acme-challenge \
        -d "$DOMAIN" \
        --email "$EMAIL" --agree-tos --non-interactive --keep-until-expiring
    local live="$ROOT_DIR/data/nginx/letsencrypt/live/$DOMAIN"
    if [ -f "$live/fullchain.pem" ]; then
        cp "$live/fullchain.pem" "$CERT_DIR/fullchain.pem"
        cp "$live/privkey.pem" "$CERT_DIR/privkey.pem"
        log_info "Let's Encrypt cert installed; reloading nginx"
        compose exec nginx nginx -s reload || compose restart nginx
    else
        log_err "certbot did not produce a certificate — check DNS for $DOMAIN points at this host and port 80 is reachable from the internet"
        exit 1
    fi
}

ensure_htpasswd() {
    local enabled
    enabled="$("$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
print(load_stack(Path('$STACK_YAML')).security.grafana_basic_auth)
")"
    [ "$enabled" = "True" ] || return 0
    mkdir -p "$ROOT_DIR/data/nginx/htpasswd"
    local file="$ROOT_DIR/data/nginx/htpasswd/grafana"
    if [ -f "$file" ]; then return 0; fi
    require_cmd openssl
    local pass user="admin"
    pass="$(openssl rand -base64 18)"
    echo "${user}:$(openssl passwd -apr1 "$pass")" > "$file"
    log_info "security.grafana_basic_auth is true — generated Basic Auth credentials for /grafana/:"
    log_info "  user=$user  password=$pass"
    log_info "  (saved to data/nginx/htpasswd/grafana; not recoverable from the hash — save this now)"
}

main() {
    local cfg_lines
    mapfile -t cfg_lines < <(read_cfg)
    TLS_MODE="${cfg_lines[0]}"
    DOMAIN="${cfg_lines[1]}"
    EMAIL="${cfg_lines[2]}"
    CERT_PATH="${cfg_lines[3]}"
    KEY_PATH="${cfg_lines[4]}"
    mkdir -p "$ROOT_DIR/data/nginx/acme-challenge"

    case "$TLS_MODE" in
        off) log_info "tls.mode=off — skipping cert setup" ;;
        byo) install_byo ;;
        self-signed) ensure_self_signed ;;
        letsencrypt)
            ensure_self_signed   # bootstrap so nginx can start at all
            if [ "${1:-}" = "--finalize" ]; then
                obtain_letsencrypt
            else
                log_info "self-signed bootstrap cert installed; run 'scripts/tls.sh --finalize' after nginx is up to get the real Let's Encrypt cert"
            fi
            ;;
        *) log_err "unknown tls.mode: $TLS_MODE"; exit 1 ;;
    esac

    ensure_htpasswd
}
main "$@"
