#!/usr/bin/env bash
# deploy/runpod/onstart.sh — runs inside the pod container on boot (passed
# as the pod's start/onstart command by provision.sh). RunPod pods ARE
# containers themselves, so "Docker + NVIDIA runtime" here means running
# Docker-in-Docker: install dockerd inside the pod, point it at the GPU via
# the NVIDIA Container Toolkit, then run the normal compose stack inside
# that inner Docker.
#
# This needs a pod template/image with privileged/docker support enabled
# (RunPod's "Docker support" pods, or any base image where `dockerd` can
# actually start — plain `runpod/pytorch` images work for this in
# practice, but RunPod's supported feature set here shifts over time; if
# dockerd refuses to start, check RunPod's current docs for the right pod
# option to enable). __REPO_URL__ is substituted by provision.sh.
set -euo pipefail
exec > >(tee -a /var/log/llm-stack-bootstrap.log) 2>&1
echo "=== llm-stack RunPod bootstrap: $(date -u +%FT%TZ) ==="

REPO_URL="__REPO_URL__"
REPO_DIR="/workspace/llm-stack"

apt-get update -qq

# --- Docker (dockerd inside the pod) ------------------------------------------
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    echo "[ok] docker already running: $(docker --version)"
else
    if ! command -v docker >/dev/null 2>&1; then
        echo "[..] installing Docker Engine"
        curl -fsSL https://get.docker.com | sh
    fi
    echo "[..] starting dockerd (no systemd in most pod images, so start it directly)"
    (service docker start || nohup dockerd >/var/log/dockerd.log 2>&1 &) || true
    for i in $(seq 1 30); do
        docker info >/dev/null 2>&1 && break
        sleep 2
    done
    docker info >/dev/null 2>&1 || { echo "[FAIL] dockerd did not come up — this pod image/template likely doesn't support Docker-in-Docker, see deploy/runpod/README.md"; exit 1; }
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

# --- model cache: point at the network volume if one is mounted --------------
# RunPod mounts a Network Volume (if you attached one at pod creation) at
# /workspace by default — which is already where we cloned the repo, so
# models land on it automatically at $REPO_DIR/data. If your volume mounts
# elsewhere, set MODELS_DIR accordingly in .env after scp'ing it up (see
# deploy/runpod/README.md).
mkdir -p "$REPO_DIR/data"

echo "=== bootstrap done: $(date -u +%FT%TZ) ==="
echo "Next: scp/runpodctl-send .env + stack.yaml to $REPO_DIR, then:"
echo "  cd $REPO_DIR && ./llmstack preflight && ./llmstack render && ./llmstack up"

# Keep the pod alive (RunPod tears down a pod whose main process exits).
sleep infinity
