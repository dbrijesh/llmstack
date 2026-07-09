#!/usr/bin/env bash
# deploy/aws/provision.sh — get a GPU box running on AWS with Docker +
# NVIDIA runtime, ready for `git clone && ./llmstack up`. Plain `aws ec2`
# CLI calls (no Terraform/CDK) so it's auditable before you point it at
# your account.
#
# Run this from your LOCAL clone (reads ../../stack.yaml + ../../.env). The
# remote instance clones its OWN fresh copy of the repo from REPO_URL via
# user-data; it never sees your local .env/stack.yaml (see README for the
# scp step).
#
# Prereqs: aws CLI v2 installed and configured (`aws configure` / SSO), an
# EC2 key pair already created in AWS_REGION (AWS_KEY_PAIR_NAME in .env).
set -euo pipefail

log_info() { echo -e "\033[0;32m[aws]\033[0m $*"; }
log_warn() { echo -e "\033[0;33m[aws]\033[0m $*" >&2; }
log_err()  { echo -e "\033[0;31m[aws]\033[0m $*" >&2; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

command -v aws >/dev/null 2>&1 || { log_err "aws CLI not found — https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html"; exit 1; }
aws sts get-caller-identity >/dev/null 2>&1 || { log_err "aws CLI not authenticated — run 'aws configure' or set up SSO first"; exit 1; }

[ -f "$ROOT_DIR/.env" ] && { set -a; source "$ROOT_DIR/.env"; set +a; } || log_warn "$ROOT_DIR/.env not found"

: "${REPO_URL:?set REPO_URL to this repos git URL, e.g. REPO_URL=https://github.com/you/llm-stack.git ./deploy/aws/provision.sh}"
: "${AWS_KEY_PAIR_NAME:?set AWS_KEY_PAIR_NAME in .env — an EC2 key pair that already exists in AWS_REGION}"

# NOTE: config is read via `mapfile -t ARR < <(python -c "...")` rather than
# `read -r ... <<EOF $(...) EOF` — nesting a multi-line python -c command
# substitution inside a heredoc body confuses bash's parser (see
# scripts/tls.sh for the same pattern used elsewhere in this repo).
PYTHON="$(command -v python3 || command -v python)"
# On Windows/git-bash, ROOT_DIR is a POSIX-style path (/e/...) that a
# native (non-MSYS) python.exe can't resolve — translate via cygpath when
# present; this is a no-op on real Linux targets where cygpath won't exist.
PY_ROOT_DIR="$ROOT_DIR"
command -v cygpath >/dev/null 2>&1 && PY_ROOT_DIR="$(cygpath -m "$ROOT_DIR")"
mapfile -t _cloud_cfg < <("$PYTHON" -c "
import sys; sys.path.insert(0, '$PY_ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
c = load_stack(Path('$PY_ROOT_DIR/stack.yaml')).deployment.cloud
print(c.instance_type or '<default>')
print(c.gpu_count)
print(c.region or '<default>')
print(c.disk_size_gb)
" | tr -d '\r')
CFG_INSTANCE_TYPE="${_cloud_cfg[0]}"
CFG_GPU_COUNT="${_cloud_cfg[1]}"
CFG_REGION="${_cloud_cfg[2]}"
CFG_DISK_GB="${_cloud_cfg[3]}"

mapfile -t _ports_cfg < <("$PYTHON" -c "
import sys; sys.path.insert(0, '$PY_ROOT_DIR/scripts')
from pathlib import Path
from schema import load_stack
cfg = load_stack(Path('$PY_ROOT_DIR/stack.yaml'))
print(cfg.stack.http_port)
print(cfg.stack.https_port)
" | tr -d '\r')
STACK_HTTP_PORT="${_ports_cfg[0]}"
STACK_HTTPS_PORT="${_ports_cfg[1]}"

export AWS_REGION="${AWS_REGION:-us-east-1}"
[ "$CFG_REGION" != "<default>" ] && export AWS_REGION="$CFG_REGION"
AWS_INSTANCE_TYPE="${AWS_INSTANCE_TYPE:-}"
[ -z "$AWS_INSTANCE_TYPE" ] && AWS_INSTANCE_TYPE="$([ "$CFG_INSTANCE_TYPE" != "<default>" ] && echo "$CFG_INSTANCE_TYPE" || echo "g5.12xlarge")"
AWS_DATA_DISK_GB="${AWS_DATA_DISK_GB:-$CFG_DISK_GB}"
AWS_SSH_SOURCE_CIDR="${AWS_SSH_SOURCE_CIDR:-0.0.0.0/0}"
TAG_NAME="${AWS_TAG_NAME:-llm-stack}"

if [ "$AWS_SSH_SOURCE_CIDR" = "0.0.0.0/0" ]; then
    log_warn "AWS_SSH_SOURCE_CIDR is unset — SSH (22) will be open to the internet. Set AWS_SSH_SOURCE_CIDR=<your-ip>/32 to restrict it."
fi

log_info "region        : $AWS_REGION"
log_info "instance type : $AWS_INSTANCE_TYPE"
log_info "data volume   : ${AWS_DATA_DISK_GB}GB EBS -> mounted at repo/data"
log_info "ports open    : 22 (from $AWS_SSH_SOURCE_CIDR), $STACK_HTTP_PORT, $STACK_HTTPS_PORT (from 0.0.0.0/0)"
[ "$CFG_GPU_COUNT" != "1" ] && log_warn "stack.yaml requests gpu_count=$CFG_GPU_COUNT — make sure $AWS_INSTANCE_TYPE actually has that many GPUs"

# --- AMI: AWS Deep Learning Base OSS Nvidia Driver AMI (Ubuntu 22.04) ------
# Ships the NVIDIA driver + Docker + NVIDIA Container Toolkit preinstalled,
# via the public SSM parameter AWS maintains per region.
AMI_ID="${AWS_AMI_ID:-}"
if [ -z "$AMI_ID" ]; then
    log_info "resolving latest Deep Learning Base OSS Nvidia Driver AMI (Ubuntu 22.04) via SSM"
    AMI_ID="$(aws ssm get-parameters \
        --names /aws/service/deeplearning/ami/x86_64/base-oss-nvidia-driver-gpu-ubuntu-22.04/latest/ami-id \
        --region "$AWS_REGION" --query 'Parameters[0].Value' --output text 2>/dev/null || true)"
    if [ -z "$AMI_ID" ] || [ "$AMI_ID" = "None" ]; then
        log_err "could not resolve a Deep Learning AMI via SSM — set AWS_AMI_ID explicitly (see README)"
        exit 1
    fi
fi
log_info "AMI           : $AMI_ID"

# --- default VPC + subnet ----------------------------------------------------
VPC_ID="$(aws ec2 describe-vpcs --region "$AWS_REGION" --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)"
if [ -z "$VPC_ID" ] || [ "$VPC_ID" = "None" ]; then
    log_err "no default VPC found in $AWS_REGION — create one or set SUBNET_ID/VPC_ID manually and adapt this script"
    exit 1
fi
SUBNET_ID="${AWS_SUBNET_ID:-$(aws ec2 describe-subnets --region "$AWS_REGION" --filters Name=vpc-id,Values="$VPC_ID" --query 'Subnets[0].SubnetId' --output text)}"

# --- security group (idempotent, tag-based lookup) ---------------------------
SG_NAME="${TAG_NAME}-sg"
SG_ID="$(aws ec2 describe-security-groups --region "$AWS_REGION" \
    --filters Name=group-name,Values="$SG_NAME" Name=vpc-id,Values="$VPC_ID" \
    --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || true)"
if [ -n "$SG_ID" ] && [ "$SG_ID" != "None" ]; then
    log_info "security group $SG_NAME already exists ($SG_ID) — reusing"
else
    log_info "creating security group $SG_NAME (allow 22, $STACK_HTTP_PORT, $STACK_HTTPS_PORT only)"
    SG_ID="$(aws ec2 create-security-group --region "$AWS_REGION" \
        --group-name "$SG_NAME" --description "llm-stack: SSH + edge ports only" --vpc-id "$VPC_ID" \
        --tag-specifications "ResourceType=security-group,Tags=[{Key=Name,Value=$TAG_NAME}]" \
        --query 'GroupId' --output text)"
    aws ec2 authorize-security-group-ingress --region "$AWS_REGION" --group-id "$SG_ID" \
        --ip-permissions "IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{CidrIp=$AWS_SSH_SOURCE_CIDR}]" >/dev/null
    aws ec2 authorize-security-group-ingress --region "$AWS_REGION" --group-id "$SG_ID" \
        --ip-permissions "IpProtocol=tcp,FromPort=$STACK_HTTP_PORT,ToPort=$STACK_HTTP_PORT,IpRanges=[{CidrIp=0.0.0.0/0}]" >/dev/null
    aws ec2 authorize-security-group-ingress --region "$AWS_REGION" --group-id "$SG_ID" \
        --ip-permissions "IpProtocol=tcp,FromPort=$STACK_HTTPS_PORT,ToPort=$STACK_HTTPS_PORT,IpRanges=[{CidrIp=0.0.0.0/0}]" >/dev/null
fi

# --- instance (idempotent, tag-based lookup) ---------------------------------
EXISTING_ID="$(aws ec2 describe-instances --region "$AWS_REGION" \
    --filters Name=tag:Name,Values="$TAG_NAME" "Name=instance-state-name,Values=pending,running,stopped,stopping" \
    --query 'Reservations[0].Instances[0].InstanceId' --output text 2>/dev/null || true)"

if [ -n "$EXISTING_ID" ] && [ "$EXISTING_ID" != "None" ]; then
    log_info "instance tagged Name=$TAG_NAME already exists ($EXISTING_ID) — skipping create"
    INSTANCE_ID="$EXISTING_ID"
else
    log_info "rendering user-data with REPO_URL"
    RENDERED_USER_DATA="$(mktemp)"
    trap 'rm -f "$RENDERED_USER_DATA"' EXIT
    sed "s#__REPO_URL__#${REPO_URL}#g" "$SCRIPT_DIR/user-data.sh" > "$RENDERED_USER_DATA"
    # aws.exe (native Windows binary under git-bash) can't resolve the MSYS
    # /tmp path inside a file:// URI — translate to a Windows path when possible.
    command -v cygpath >/dev/null 2>&1 && RENDERED_USER_DATA="$(cygpath -m "$RENDERED_USER_DATA")"

    log_info "launching instance (this can take a minute)"
    INSTANCE_ID="$(aws ec2 run-instances --region "$AWS_REGION" \
        --image-id "$AMI_ID" \
        --instance-type "$AWS_INSTANCE_TYPE" \
        --key-name "$AWS_KEY_PAIR_NAME" \
        --security-group-ids "$SG_ID" \
        --subnet-id "$SUBNET_ID" \
        --user-data "file://$RENDERED_USER_DATA" \
        --block-device-mappings "[{\"DeviceName\":\"/dev/sdf\",\"Ebs\":{\"VolumeSize\":${AWS_DATA_DISK_GB},\"VolumeType\":\"gp3\",\"DeleteOnTermination\":true}}]" \
        --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$TAG_NAME}]" "ResourceType=volume,Tags=[{Key=Name,Value=$TAG_NAME}]" \
        --count 1 \
        --query 'Instances[0].InstanceId' --output text)"
    log_info "instance $INSTANCE_ID launched — waiting for it to enter 'running' state"
    aws ec2 wait instance-running --region "$AWS_REGION" --instance-ids "$INSTANCE_ID"
fi

# --- Elastic IP (idempotent, tag-based lookup) --------------------------------
ALLOC_ID="$(aws ec2 describe-addresses --region "$AWS_REGION" \
    --filters Name=tag:Name,Values="$TAG_NAME" --query 'Addresses[0].AllocationId' --output text 2>/dev/null || true)"
if [ -n "$ALLOC_ID" ] && [ "$ALLOC_ID" != "None" ]; then
    log_info "Elastic IP already allocated ($ALLOC_ID) — reusing"
else
    log_info "allocating Elastic IP"
    ALLOC_ID="$(aws ec2 allocate-address --region "$AWS_REGION" --domain vpc \
        --tag-specifications "ResourceType=elastic-ip,Tags=[{Key=Name,Value=$TAG_NAME}]" \
        --query 'AllocationId' --output text)"
fi
aws ec2 associate-address --region "$AWS_REGION" --instance-id "$INSTANCE_ID" --allocation-id "$ALLOC_ID" >/dev/null
PUBLIC_IP="$(aws ec2 describe-addresses --region "$AWS_REGION" --allocation-ids "$ALLOC_ID" --query 'Addresses[0].PublicIp' --output text)"

cat <<EOF

============================================================
Instance is up: $INSTANCE_ID
Public IP (Elastic, stable): $PUBLIC_IP
============================================================

user-data is still running in the background (driver/docker checks, EBS
volume mount, git clone of $REPO_URL). Give it a minute or two, then:

  1. Copy your local secrets up (user-data deliberately never sees these):
       scp -i <your-key.pem> $ROOT_DIR/.env $ROOT_DIR/stack.yaml \\
           ubuntu@${PUBLIC_IP}:/opt/llm-stack/llm-stack/

  2. SSH in and bring the stack up:
       ssh -i <your-key.pem> ubuntu@${PUBLIC_IP}
       cd /opt/llm-stack/llm-stack
       ./llmstack preflight && ./llmstack render && ./llmstack up
       ./llmstack test

  3. Point DNS at $PUBLIC_IP for stack.yaml's stack.domain, or hit
     https://$PUBLIC_IP directly.

Tail bootstrap progress with:
  ssh -i <your-key.pem> ubuntu@${PUBLIC_IP} 'tail -f /var/log/llm-stack-bootstrap.log'
EOF
