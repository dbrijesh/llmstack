#!/usr/bin/env bash
# scripts/preflight.sh — verify (and optionally install) host prerequisites
# for docker-compose deployment on bare-metal/VM Ubuntu 22.04/24.04.
# Safe to run on any Linux; auto-install offers are Ubuntu/apt-specific and
# always ask for confirmation first.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib.sh
source "$SCRIPT_DIR/lib.sh"

FAIL=0
WARN=0

check() { # check <label> <command...>
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then
        echo "  [ok]   $label"
        return 0
    else
        echo "  [FAIL] $label"
        FAIL=1
        return 1
    fi
}

confirm_install() {
    local what="$1" cmd="$2"
    read -r -p "  install $what now via '$cmd'? [y/N] " ans
    if [[ "$ans" =~ ^[Yy]$ ]]; then
        eval "$cmd"
    else
        log_warn "skipped installing $what — install manually before './llmstack up'"
        WARN=1
    fi
}

echo "== OS =="
if [ -f /etc/os-release ]; then
    . /etc/os-release
    echo "  detected: $PRETTY_NAME"
    if [ "${ID:-}" = "ubuntu" ] && [[ "${VERSION_ID:-}" =~ ^(22\.04|24\.04)$ ]]; then
        echo "  [ok]   Ubuntu $VERSION_ID is a tested target"
    else
        log_warn "untested OS — scripts assume Ubuntu 22.04/24.04; proceed with care"
        WARN=1
    fi
else
    log_warn "cannot detect OS (no /etc/os-release) — assuming non-Linux dev/test host"
    WARN=1
fi

echo "== NVIDIA driver / GPUs =="
if command -v nvidia-smi >/dev/null 2>&1; then
    echo "  [ok]   nvidia-smi found"
    nvidia-smi --query-gpu=index,name,memory.total,driver_version --format=csv,noheader | sed 's/^/    /'
else
    echo "  [FAIL] nvidia-smi not found"
    if command -v apt-get >/dev/null 2>&1; then
        confirm_install "NVIDIA driver (ubuntu-drivers-common + recommended driver)" \
            "sudo apt-get update && sudo apt-get install -y ubuntu-drivers-common && sudo ubuntu-drivers autoinstall"
        log_warn "a reboot is required after installing the NVIDIA driver"
    else
        FAIL=1
    fi
fi

echo "== Docker =="
if command -v docker >/dev/null 2>&1; then
    check "docker daemon reachable" docker info
else
    echo "  [FAIL] docker not found"
    if command -v apt-get >/dev/null 2>&1; then
        confirm_install "Docker Engine (get.docker.com)" \
            "curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker \$USER"
        log_warn "log out/in (or 'newgrp docker') for group membership to take effect"
    else
        FAIL=1
    fi
fi

echo "== Docker Compose plugin =="
check "docker compose v2" docker compose version || {
    if command -v apt-get >/dev/null 2>&1; then
        confirm_install "docker-compose-plugin" \
            "sudo apt-get update && sudo apt-get install -y docker-compose-plugin"
    fi
}

echo "== NVIDIA Container Toolkit =="
if docker info 2>/dev/null | grep -qi nvidia; then
    echo "  [ok]   nvidia runtime registered with docker"
else
    echo "  [FAIL] nvidia container runtime not registered with docker"
    if command -v apt-get >/dev/null 2>&1; then
        confirm_install "NVIDIA Container Toolkit" '
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg && \
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
  sed "s#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g" | \
  sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list && \
sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit && \
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker'
    else
        FAIL=1
    fi
fi

echo "== Disk space (repo volume) =="
AVAIL_GB=$(df -Pk "$ROOT_DIR" | awk 'NR==2 {print int($4/1024/1024)}')
echo "  ${AVAIL_GB}GB available at $ROOT_DIR"
if [ "$AVAIL_GB" -lt 100 ]; then
    log_warn "less than 100GB free — model weights alone can exceed this (see docs/SIZING.md)"
    WARN=1
fi

echo "== Ports free (host-exposed only: http/https from stack.yaml) =="
load_env --optional
PORTS="$("$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
cfg = load_stack(Path('$STACK_YAML'))
print(cfg.stack.http_port, cfg.stack.https_port)
" 2>/dev/null || echo "80 443")"
for p in $PORTS; do
    if command -v ss >/dev/null 2>&1 && ss -ltn 2>/dev/null | grep -q ":$p "; then
        echo "  [FAIL] port $p already in use"
        FAIL=1
    else
        echo "  [ok]   port $p free"
    fi
done

echo
if [ "$FAIL" -ne 0 ]; then
    log_err "preflight found blocking issues — resolve them before './llmstack up'"
    exit 1
elif [ "$WARN" -ne 0 ]; then
    log_warn "preflight passed with warnings"
else
    log_info "preflight OK"
fi
