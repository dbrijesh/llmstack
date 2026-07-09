#!/usr/bin/env bash
# deploy/aws/teardown.sh — destroys everything provision.sh created (found
# by the Name=llm-stack tag, or AWS_TAG_NAME if you overrode it). Confirmed-
# destructive: requires typing "yes", or pass --yes to skip (e.g. in CI).
set -euo pipefail

log_info() { echo -e "\033[0;32m[aws]\033[0m $*"; }
log_warn() { echo -e "\033[0;33m[aws]\033[0m $*" >&2; }
log_err()  { echo -e "\033[0;31m[aws]\033[0m $*" >&2; }

command -v aws >/dev/null 2>&1 || { log_err "aws CLI not found"; exit 1; }
aws sts get-caller-identity >/dev/null 2>&1 || { log_err "aws CLI not authenticated"; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
[ -f "$ROOT_DIR/.env" ] && { set -a; source "$ROOT_DIR/.env"; set +a; }

export AWS_REGION="${AWS_REGION:-us-east-1}"
TAG_NAME="${AWS_TAG_NAME:-llm-stack}"
ASSUME_YES=0
[ "${1:-}" = "--yes" ] && ASSUME_YES=1

INSTANCE_IDS="$(aws ec2 describe-instances --region "$AWS_REGION" \
    --filters Name=tag:Name,Values="$TAG_NAME" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
    --query 'Reservations[].Instances[].InstanceId' --output text)"
SG_ID="$(aws ec2 describe-security-groups --region "$AWS_REGION" \
    --filters Name=group-name,Values="${TAG_NAME}-sg" --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || true)"
ALLOC_ID="$(aws ec2 describe-addresses --region "$AWS_REGION" \
    --filters Name=tag:Name,Values="$TAG_NAME" --query 'Addresses[0].AllocationId' --output text 2>/dev/null || true)"

if [ -z "$INSTANCE_IDS" ] && { [ -z "$SG_ID" ] || [ "$SG_ID" = "None" ]; } && { [ -z "$ALLOC_ID" ] || [ "$ALLOC_ID" = "None" ]; }; then
    log_info "nothing tagged Name=$TAG_NAME found in $AWS_REGION — nothing to do"
    exit 0
fi

echo "This will terminate/release, in region $AWS_REGION, everything tagged Name=$TAG_NAME:"
[ -n "$INSTANCE_IDS" ] && echo "  instances: $INSTANCE_IDS"
[ -n "$ALLOC_ID" ] && [ "$ALLOC_ID" != "None" ] && echo "  elastic IP allocation: $ALLOC_ID"
[ -n "$SG_ID" ] && [ "$SG_ID" != "None" ] && echo "  security group: $SG_ID"
echo "The instance's data EBS volume is tagged DeleteOnTermination=true and will be destroyed with it."

if [ "$ASSUME_YES" -ne 1 ]; then
    read -r -p "Type 'yes' to confirm: " confirm
    [ "$confirm" = "yes" ] || { log_err "aborting"; exit 1; }
fi

if [ -n "$INSTANCE_IDS" ]; then
    log_info "terminating instance(s): $INSTANCE_IDS"
    aws ec2 terminate-instances --region "$AWS_REGION" --instance-ids $INSTANCE_IDS >/dev/null
    aws ec2 wait instance-terminated --region "$AWS_REGION" --instance-ids $INSTANCE_IDS
fi

if [ -n "$ALLOC_ID" ] && [ "$ALLOC_ID" != "None" ]; then
    log_info "releasing Elastic IP $ALLOC_ID"
    aws ec2 release-address --region "$AWS_REGION" --allocation-id "$ALLOC_ID" || log_warn "could not release $ALLOC_ID (may still be associating)"
fi

if [ -n "$SG_ID" ] && [ "$SG_ID" != "None" ]; then
    log_info "deleting security group $SG_ID"
    aws ec2 delete-security-group --region "$AWS_REGION" --group-id "$SG_ID" || log_warn "could not delete $SG_ID yet — AWS can lag a few seconds after instance termination; rerun if this fails"
fi

log_info "teardown complete"
