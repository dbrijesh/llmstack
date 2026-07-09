#!/usr/bin/env bash
# deploy/aws/user-data.sh — EC2 user-data, run once as root on first boot.
# Job: confirm/install Docker + NVIDIA Container Toolkit, format+mount the
# extra EBS volume, clone the repo. Deliberately does NOT run
# `./llmstack up` — that needs .env/stack.yaml, which are secrets and get
# scp'd up by hand (see provision.sh's printed next-steps).
#
# The AWS Deep Learning Base OSS Nvidia Driver AMI (the default AMI this
# stack uses) ships the NVIDIA driver + Docker + NVIDIA Container Toolkit
# preinstalled, so most of this is a fast no-op confirmation. If you point
# AWS_AMI_ID at a plain Ubuntu 22.04 AMI instead, the driver install branch
# below will apt-install one, but that generally wants a reboot before
# nvidia-smi works — rerun this script by hand over SSH after rebooting if
# you go that route.
#
# __REPO_URL__ is substituted by provision.sh before this file is uploaded.
set -euo pipefail
exec > >(tee -a /var/log/llm-stack-bootstrap.log) 2>&1
echo "=== llm-stack bootstrap: $(date -u +%FT%TZ) ==="

REPO_URL="__REPO_URL__"
REPO_DIR="/opt/llm-stack/llm-stack"

# --- Docker ------------------------------------------------------------------
if command -v docker >/dev/null 2>&1; then
    echo "[ok] docker already present: $(docker --version)"
else
    echo "[..] installing Docker Engine"
    curl -fsSL https://get.docker.com | sh
    usermod -aG docker ubuntu || true
fi

# --- NVIDIA driver + Container Toolkit ----------------------------------------
if command -v nvidia-smi >/dev/null 2>&1; then
    echo "[ok] nvidia-smi present: $(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader | head -1)"
else
    echo "[..] no nvidia-smi found — installing NVIDIA driver (a reboot may be required; rerun this script after)"
    apt-get update && apt-get install -y ubuntu-drivers-common && ubuntu-drivers autoinstall || true
fi

if docker info 2>/dev/null | grep -qi nvidia; then
    echo "[ok] NVIDIA container runtime already registered with docker"
else
    echo "[..] installing NVIDIA Container Toolkit"
    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
    curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
        sed "s#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g" | \
        tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
    apt-get update && apt-get install -y nvidia-container-toolkit
    nvidia-ctk runtime configure --runtime=docker
    systemctl restart docker
fi

# --- clone (or update) the repo -----------------------------------------------
mkdir -p /opt/llm-stack
if [ -d "$REPO_DIR/.git" ]; then
    echo "[ok] repo already cloned at $REPO_DIR"
else
    echo "[..] cloning $REPO_URL"
    git clone "$REPO_URL" "$REPO_DIR"
fi
mkdir -p "$REPO_DIR/data"

# --- data EBS volume: find it, format (if needed), mount at REPO_DIR/data ----
# On Nitro-based instances (g5/g6/p4 all are) EBS volumes show up as NVMe
# block devices (/dev/nvme1n1, ...), NOT the /dev/sdf name requested at
# launch — so we find the non-root disk dynamically instead of hardcoding a
# device path.
ROOT_SRC="$(findmnt -no SOURCE / || true)"
ROOT_DISK="$(lsblk -no PKNAME "$ROOT_SRC" 2>/dev/null | head -1)"
[ -z "$ROOT_DISK" ] && ROOT_DISK="$(basename "$ROOT_SRC" | sed -E 's/p?[0-9]+$//')"

DATA_DEVICE=""
for i in $(seq 1 30); do
    DATA_DEVICE="$(lsblk -dno NAME,TYPE | awk '$2=="disk"{print $1}' | grep -v "^${ROOT_DISK}$" | head -1 || true)"
    [ -n "$DATA_DEVICE" ] && break
    echo "[..] waiting for the data EBS volume to attach ($i/30)"
    sleep 2
done

if [ -n "$DATA_DEVICE" ]; then
    DATA_DEVICE="/dev/$DATA_DEVICE"
    echo "[ok] data volume detected at $DATA_DEVICE (root disk is /dev/$ROOT_DISK)"
    if ! blkid "$DATA_DEVICE" >/dev/null 2>&1; then
        echo "[..] formatting $DATA_DEVICE (ext4) — first boot only"
        mkfs.ext4 -F "$DATA_DEVICE"
    else
        echo "[ok] $DATA_DEVICE already has a filesystem — not reformatting"
    fi
    if ! mountpoint -q "$REPO_DIR/data"; then
        mount "$DATA_DEVICE" "$REPO_DIR/data"
    fi
    DISK_UUID="$(blkid -s UUID -o value "$DATA_DEVICE")"
    grep -q "$DISK_UUID" /etc/fstab || echo "UUID=$DISK_UUID $REPO_DIR/data ext4 defaults,nofail 0 2" >> /etc/fstab
else
    echo "[WARN] no extra EBS volume found — models will land on the root volume under $REPO_DIR/data instead"
fi

chown -R ubuntu:ubuntu /opt/llm-stack

echo "=== bootstrap done: $(date -u +%FT%TZ) ==="
echo "Next: scp .env + stack.yaml to $REPO_DIR, then ssh in and run:"
echo "  cd $REPO_DIR && ./llmstack preflight && ./llmstack render && ./llmstack up"
