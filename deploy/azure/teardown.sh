#!/usr/bin/env bash
# deploy/azure/teardown.sh — destroys everything provision.sh created by
# deleting the whole resource group. Confirmed-destructive: requires typing
# the resource group name back, or pass --yes to skip (e.g. in CI).
set -euo pipefail

log_info() { echo -e "\033[0;32m[azure]\033[0m $*"; }
log_err()  { echo -e "\033[0;31m[azure]\033[0m $*" >&2; }

command -v az >/dev/null 2>&1 || { log_err "az CLI not found"; exit 1; }
az account show >/dev/null 2>&1 || { log_err "not logged in — run 'az login' first"; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
[ -f "$ROOT_DIR/.env" ] && { set -a; source "$ROOT_DIR/.env"; set +a; }

AZURE_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-llm-stack-rg}"
ASSUME_YES=0
[ "${1:-}" = "--yes" ] && ASSUME_YES=1

if ! az group show --name "$AZURE_RESOURCE_GROUP" >/dev/null 2>&1; then
    log_info "resource group $AZURE_RESOURCE_GROUP does not exist — nothing to do"
    exit 0
fi

echo "This deletes resource group '$AZURE_RESOURCE_GROUP' and EVERYTHING in it"
echo "(VM, disks, NIC, public IP, NSG). This is not reversible."
az resource list --resource-group "$AZURE_RESOURCE_GROUP" --output table || true

if [ "$ASSUME_YES" -ne 1 ]; then
    read -r -p "Type the resource group name to confirm deletion: " confirm
    if [ "$confirm" != "$AZURE_RESOURCE_GROUP" ]; then
        log_err "confirmation did not match — aborting"
        exit 1
    fi
fi

log_info "deleting resource group $AZURE_RESOURCE_GROUP (async, use 'az group show' to poll)"
az group delete --name "$AZURE_RESOURCE_GROUP" --yes --no-wait
log_info "delete requested. Run 'az group exists --name $AZURE_RESOURCE_GROUP' to check when it's gone."
