#!/usr/bin/env bash
# deploy/azure/provision.sh — get a GPU box running on Azure with Docker +
# NVIDIA runtime, ready for `git clone && ./llmstack up`. Uses the az CLI
# directly (no Bicep/Terraform) so the whole thing is readable top to bottom
# before you run it against your subscription.
#
# Run this from your LOCAL clone of llm-stack (it reads ../../stack.yaml and
# ../../.env for sizing/credentials, and provisions a REMOTE VM that clones
# its own fresh copy of the repo from REPO_URL). It does NOT push your local
# .env/stack.yaml to the VM automatically — see the printed next-steps and
# README.md for the scp step (cloud-init has no safe way to pull secrets).
#
# Prereqs: az CLI installed and `az login` already done, jq not required.
set -euo pipefail

log_info() { echo -e "\033[0;32m[azure]\033[0m $*"; }
log_warn() { echo -e "\033[0;33m[azure]\033[0m $*" >&2; }
log_err()  { echo -e "\033[0;31m[azure]\033[0m $*" >&2; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

command -v az >/dev/null 2>&1 || { log_err "az CLI not found — https://learn.microsoft.com/cli/azure/install-azure-cli"; exit 1; }
az account show >/dev/null 2>&1 || { log_err "not logged in — run 'az login' first"; exit 1; }

# --- credentials / settings from .env --------------------------------------
if [ -f "$ROOT_DIR/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    source "$ROOT_DIR/.env"
    set +a
else
    log_warn "$ROOT_DIR/.env not found — AZURE_SUBSCRIPTION_ID/AZURE_LOCATION won't be picked up from it"
fi

: "${REPO_URL:?set REPO_URL to this repos git URL, e.g. REPO_URL=https://github.com/you/llm-stack.git ./deploy/azure/provision.sh}"

if [ -n "${AZURE_SUBSCRIPTION_ID:-}" ]; then
    az account set --subscription "$AZURE_SUBSCRIPTION_ID"
fi

# --- sizing from stack.yaml (deployment.cloud.*) ----------------------------
# NOTE: config is read via `mapfile -t ARR < <(python -c "...")` rather than
# `read -r ... <<EOF $(...) EOF` — nesting a multi-line python -c command
# substitution inside a heredoc body confuses bash's parser (see
# scripts/tls.sh for the same pattern used elsewhere in this repo).
PYTHON="$(command -v python3 || command -v python)"
mapfile -t _cloud_cfg < <("$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
c = load_stack(Path('$ROOT_DIR/stack.yaml')).deployment.cloud
print(c.instance_type or '<default>')
print(c.gpu_count)
print(c.region or '<default>')
print(c.disk_size_gb)
")
CFG_INSTANCE_TYPE="${_cloud_cfg[0]}"
CFG_GPU_COUNT="${_cloud_cfg[1]}"
CFG_REGION="${_cloud_cfg[2]}"
CFG_DISK_GB="${_cloud_cfg[3]}"

mapfile -t _ports_cfg < <("$PYTHON" -c "
import sys; sys.path.insert(0, '$ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
cfg = load_stack(Path('$ROOT_DIR/stack.yaml'))
print(cfg.stack.http_port)
print(cfg.stack.https_port)
")
STACK_HTTP_PORT="${_ports_cfg[0]}"
STACK_HTTPS_PORT="${_ports_cfg[1]}"

# --- tunables (env-overridable; defaults are sane for a single-node deploy) -
AZURE_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-llm-stack-rg}"
AZURE_VM_NAME="${AZURE_VM_NAME:-llm-stack-vm}"
AZURE_ADMIN_USER="${AZURE_ADMIN_USER:-azureuser}"
AZURE_LOCATION="${AZURE_LOCATION:-eastus}"
[ "$CFG_REGION" != "<default>" ] && AZURE_LOCATION="$CFG_REGION"
AZURE_VM_SIZE="${AZURE_VM_SIZE:-}"
[ -z "$AZURE_VM_SIZE" ] && AZURE_VM_SIZE="$([ "$CFG_INSTANCE_TYPE" != "<default>" ] && echo "$CFG_INSTANCE_TYPE" || echo "Standard_NC24ads_A100_v4")"
# Ubuntu-HPC marketplace image: NVIDIA driver + Docker + NVIDIA Container
# Toolkit ship preinstalled, so cloud-init just confirms them (fast, no
# reboot needed). Override to a plain Ubuntu 22.04 image if you'd rather
# have cloud-init install everything from scratch (see README caveats).
AZURE_IMAGE="${AZURE_IMAGE:-microsoft-dsvm:ubuntu-hpc:2204:latest}"
AZURE_DATA_DISK_GB="${AZURE_DATA_DISK_GB:-$CFG_DISK_GB}"
AZURE_SSH_SOURCE_IP="${AZURE_SSH_SOURCE_IP:-*}"   # restrict to your IP/CIDR, e.g. 203.0.113.4/32
AZURE_NSG_NAME="${AZURE_VM_NAME}-nsg"

if [ "$AZURE_SSH_SOURCE_IP" = "*" ]; then
    log_warn "AZURE_SSH_SOURCE_IP is unset — SSH (22) will be open to the internet. Set AZURE_SSH_SOURCE_IP=<your-ip>/32 to restrict it."
fi

log_info "resource group : $AZURE_RESOURCE_GROUP ($AZURE_LOCATION)"
log_info "vm             : $AZURE_VM_NAME ($AZURE_VM_SIZE, image=$AZURE_IMAGE)"
log_info "data disk      : ${AZURE_DATA_DISK_GB}GB -> mounted at repo/data on the VM"
log_info "ports open     : 22 (from ${AZURE_SSH_SOURCE_IP}), ${STACK_HTTP_PORT}, ${STACK_HTTPS_PORT} (from *)"
[ "$CFG_GPU_COUNT" != "1" ] && log_warn "stack.yaml requests gpu_count=$CFG_GPU_COUNT — make sure AZURE_VM_SIZE=$AZURE_VM_SIZE actually has that many GPUs"

# --- resource group (idempotent) --------------------------------------------
if az group show --name "$AZURE_RESOURCE_GROUP" >/dev/null 2>&1; then
    log_info "resource group $AZURE_RESOURCE_GROUP already exists — reusing"
else
    log_info "creating resource group $AZURE_RESOURCE_GROUP"
    az group create --name "$AZURE_RESOURCE_GROUP" --location "$AZURE_LOCATION" >/dev/null
fi

# --- network security group (idempotent) ------------------------------------
if az network nsg show --resource-group "$AZURE_RESOURCE_GROUP" --name "$AZURE_NSG_NAME" >/dev/null 2>&1; then
    log_info "NSG $AZURE_NSG_NAME already exists — reusing"
else
    log_info "creating NSG $AZURE_NSG_NAME (allow 22, ${STACK_HTTP_PORT}, ${STACK_HTTPS_PORT} only)"
    az network nsg create --resource-group "$AZURE_RESOURCE_GROUP" --name "$AZURE_NSG_NAME" --location "$AZURE_LOCATION" >/dev/null
    az network nsg rule create --resource-group "$AZURE_RESOURCE_GROUP" --nsg-name "$AZURE_NSG_NAME" \
        --name allow-ssh --priority 100 --access Allow --protocol Tcp --direction Inbound \
        --source-address-prefixes "$AZURE_SSH_SOURCE_IP" --destination-port-ranges 22 >/dev/null
    az network nsg rule create --resource-group "$AZURE_RESOURCE_GROUP" --nsg-name "$AZURE_NSG_NAME" \
        --name allow-http --priority 110 --access Allow --protocol Tcp --direction Inbound \
        --source-address-prefixes '*' --destination-port-ranges "$STACK_HTTP_PORT" >/dev/null
    az network nsg rule create --resource-group "$AZURE_RESOURCE_GROUP" --nsg-name "$AZURE_NSG_NAME" \
        --name allow-https --priority 120 --access Allow --protocol Tcp --direction Inbound \
        --source-address-prefixes '*' --destination-port-ranges "$STACK_HTTPS_PORT" >/dev/null
fi

# --- cloud-init: render REPO_URL into a temp copy ---------------------------
RENDERED_CLOUD_INIT="$(mktemp)"
trap 'rm -f "$RENDERED_CLOUD_INIT"' EXIT
sed "s#__REPO_URL__#${REPO_URL}#g" "$SCRIPT_DIR/cloud-init.yaml" > "$RENDERED_CLOUD_INIT"

# --- the VM itself (idempotent) ---------------------------------------------
if az vm show --resource-group "$AZURE_RESOURCE_GROUP" --name "$AZURE_VM_NAME" >/dev/null 2>&1; then
    log_info "VM $AZURE_VM_NAME already exists — skipping create"
else
    log_info "creating VM $AZURE_VM_NAME (this can take several minutes)"
    az vm create \
        --resource-group "$AZURE_RESOURCE_GROUP" \
        --name "$AZURE_VM_NAME" \
        --location "$AZURE_LOCATION" \
        --image "$AZURE_IMAGE" \
        --size "$AZURE_VM_SIZE" \
        --admin-username "$AZURE_ADMIN_USER" \
        --generate-ssh-keys \
        --nsg "$AZURE_NSG_NAME" \
        --public-ip-sku Standard \
        --os-disk-size-gb 100 \
        --data-disk-sizes-gb "$AZURE_DATA_DISK_GB" \
        --custom-data "$RENDERED_CLOUD_INIT" \
        >/dev/null
    log_info "VM created"
fi

PUBLIC_IP="$(az vm show -d --resource-group "$AZURE_RESOURCE_GROUP" --name "$AZURE_VM_NAME" --query publicIps -o tsv)"

# --- optional DNS record ------------------------------------------------------
# Set AZURE_DNS_ZONE (e.g. "example.com", must already exist as an Azure DNS
# zone in this subscription) and AZURE_DNS_RECORD (defaults to stack.yaml's
# stack.name) to get an A record pointing at the VM's public IP.
if [ -n "${AZURE_DNS_ZONE:-}" ]; then
    AZURE_DNS_RECORD="${AZURE_DNS_RECORD:-llm-stack}"
    log_info "upserting DNS A record ${AZURE_DNS_RECORD}.${AZURE_DNS_ZONE} -> $PUBLIC_IP"
    az network dns record-set a add-record \
        --resource-group "$AZURE_RESOURCE_GROUP" \
        --zone-name "$AZURE_DNS_ZONE" \
        --record-set-name "$AZURE_DNS_RECORD" \
        --ipv4-address "$PUBLIC_IP" >/dev/null || log_warn "DNS record creation failed — check AZURE_DNS_ZONE exists and you have permissions"
fi

cat <<EOF

============================================================
VM is up: $AZURE_VM_NAME
Public IP: $PUBLIC_IP
============================================================

cloud-init is still running in the background (driver/docker checks, disk
mount, git clone of $REPO_URL). Give it a minute or two, then:

  1. Copy your local secrets up (cloud-init deliberately never sees these):
       scp $ROOT_DIR/.env $ROOT_DIR/stack.yaml \\
           ${AZURE_ADMIN_USER}@${PUBLIC_IP}:/opt/llm-stack/llm-stack/

  2. SSH in and bring the stack up:
       ssh ${AZURE_ADMIN_USER}@${PUBLIC_IP}
       cd /opt/llm-stack/llm-stack
       ./llmstack preflight && ./llmstack render && ./llmstack up
       ./llmstack test

  3. Point DNS (if not using AZURE_DNS_ZONE above) at $PUBLIC_IP for
     stack.yaml's stack.domain, or just hit https://$PUBLIC_IP directly.

Tail cloud-init progress with:
  ssh ${AZURE_ADMIN_USER}@${PUBLIC_IP} 'sudo cloud-init status --wait && cat /var/log/llm-stack-bootstrap.log'
EOF
