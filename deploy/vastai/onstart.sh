#!/usr/bin/env bash
# deploy/vastai/onstart.sh — runs on first boot inside the Vast.ai instance
# (uploaded via `vastai create instance --onstart <this file>`). Vast.ai
# instances are Docker containers on someone else's host, same situation as
# RunPod: "Docker + NVIDIA runtime" means an inner dockerd inside the
# instance. __REPO_URL__ is substituted by provision.sh before upload.
set -euo pipefail
exec > >(tee -a /var/log/llm-stack-bootstrap.log) 2>&1
echo "=== llm-stack Vast.ai bootstrap: $(date -u +%FT%TZ) ==="

REPO_URL="__REPO_URL__"
REPO_DIR="/workspace/llm-stack"

apt-get update -qq || true

# --- Docker (dockerd inside the instance) -------------------------------------
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    echo "[ok] docker already running: $(docker --version)"
else
    if ! command -v docker >/dev/null 2>&1; then
        echo "[..] installing Docker Engine"
        curl -fsSL https://get.docker.com | sh
    fi
    echo "[..] starting dockerd (no systemd in most instance images)"
    (service docker start || nohup dockerd >/var/log/dockerd.log 2>&1 &) || true
    for i in $(seq 1 30); do
        docker info >/dev/null 2>&1 && break
        sleep 2
    done
    docker info >/dev/null 2>&1 || { echo "[FAIL] dockerd did not come up — this instance's image likely doesn't support Docker-in-Docker, see deploy/vastai/README.md"; exit 1; }
fi

# --- NVIDIA Container Toolkit (so the INNER dockerd can hand GPUs to vLLM) ----
if docker info 2>/dev/null | grep -qi nvidia; then
    echo "[ok] NVIDIA container runtime already registered with the inner docker"
else
    echo "[..] installing NVIDIA Container Toolkit"
    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
    curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
        sed "s#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g" | \
        tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
    apt-get update -qq && apt-get install -y nvidia-container-toolkit
    nvidia-ctk runtime configure --runtime=docker
    service docker restart || { pkill dockerd || true; nohup dockerd >/var/log/dockerd.log 2>&1 & sleep 3; }
fi

# --- clone (or update) the repo -----------------------------------------------
mkdir -p /workspace
if [ -d "$REPO_DIR/.git" ]; then
    echo "[ok] repo already cloned at $REPO_DIR"
else
    echo "[..] cloning $REPO_URL"
    git clone "$REPO_URL" "$REPO_DIR"
fi
mkdir -p "$REPO_DIR/data"

echo "=== bootstrap done: $(date -u +%FT%TZ) ==="
echo "Next: scp .env + stack.yaml to $REPO_DIR (see README for Vast.ai's port"
echo "mapping — use 'vastai show instance <id>' for the actual SSH port), then:"
echo "  cd $REPO_DIR && ./llmstack preflight && ./llmstack render && ./llmstack up"

# Keep the instance's main process alive.
sleep infinity
