# AWS deployment

Thin `aws ec2` CLI wrapper — no Terraform/CDK. Reads sizing from
`stack.yaml` (`deployment.cloud.*`) and credentials/region from `.env`
(`AWS_REGION`, `AWS_KEY_PAIR_NAME`). One instance, one security group, one
EBS data volume, one Elastic IP.

## What it creates

- A g5/g6/p4 GPU instance (`deployment.cloud.instance_type`, default
  `g5.12xlarge`) using the AWS **Deep Learning Base OSS Nvidia Driver AMI**
  (Ubuntu 22.04 — NVIDIA driver + Docker + NVIDIA Container Toolkit
  preinstalled; resolved automatically via the public SSM parameter AWS
  maintains, or pin one with `AWS_AMI_ID`)
- A security group allowing **only**: 22 (SSH, restrict with
  `AWS_SSH_SOURCE_CIDR`), and `stack.yaml`'s `http_port`/`https_port`
  (default 80/443) from anywhere
- An EBS volume sized `deployment.cloud.disk_size_gb` (default 200GB, gp3),
  mounted at `<repo>/data` on the instance (models, Postgres, Grafana, etc.
  all live there per the compose stack)
- An Elastic IP, allocated and associated, so the box has a stable address
  for DNS across stop/start cycles

Requires an EC2 key pair to already exist in the target region
(`AWS_KEY_PAIR_NAME` in `.env`) — create one with `aws ec2 create-key-pair`
or in the console if you don't have one.

## Usage

```bash
# from your local clone, with aws CLI v2 configured (aws configure / SSO)
cp .env.example .env   # fill in AWS_REGION, AWS_KEY_PAIR_NAME, etc.
REPO_URL=https://github.com/you/llm-stack.git ./deploy/aws/provision.sh
```

`REPO_URL` is required — it's what the instance clones on boot. It is not a
secret so it's fine to pass on the command line or export it.

The script is idempotent: rerunning it reuses an existing security group,
tagged instance, or Elastic IP instead of creating duplicates (lookups are
by the `Name=llm-stack` tag; override with `AWS_TAG_NAME`).

### After provisioning

user-data cannot safely pull your `.env`/`stack.yaml` (they contain
secrets), so the script prints an `scp` command to push them up, then SSH in
and run the normal flow:

```bash
scp -i <your-key.pem> .env stack.yaml ubuntu@<elastic-ip>:/opt/llm-stack/llm-stack/
ssh -i <your-key.pem> ubuntu@<elastic-ip>
cd /opt/llm-stack/llm-stack
./llmstack preflight && ./llmstack render && ./llmstack up
./llmstack test
```

### Teardown

```bash
./deploy/aws/teardown.sh          # prompts for confirmation
./deploy/aws/teardown.sh --yes    # skip confirmation (e.g. CI)
```

Terminates the tagged instance (the EBS data volume is
`DeleteOnTermination=true` and goes with it), releases the Elastic IP, and
deletes the security group.

## Cost notes (check current pricing — these change)

Rough **on-demand** us-east-1 pricing as of early 2025; always check the
[EC2 pricing page](https://aws.amazon.com/ec2/pricing/on-demand/) for your
region:

| Instance type | GPUs | Approx $/hr (on-demand) |
|---|---|---|
| `g5.xlarge` | 1x A10G 24GB | ~$1.01/hr |
| `g5.12xlarge` | 4x A10G 24GB | ~$5.67/hr |
| `g6.12xlarge` | 4x L4 24GB | ~$4.60/hr |
| `p4d.24xlarge` | 8x A100 40GB | ~$32.77/hr |
| `p5.48xlarge` | 8x H100 80GB | ~$98/hr |

Spot instances can cut this 50-70% but can be reclaimed with 2 minutes'
notice — fine for experimentation, risky for a serving endpoint without a
retry/fallback story. Reserved/Savings Plans are the usual lever for
long-running production boxes. GPU instance types are also
vCPU-quota-gated per region/account — request a service quota increase
ahead of time if `run-instances` fails with an insufficient-capacity or
quota error.

Don't forget EBS volume cost (~$0.08/GB-month for gp3) and data transfer
out charges for streamed inference responses.
