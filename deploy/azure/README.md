# Azure deployment

Thin `az` CLI wrapper — no Bicep/Terraform. Reads sizing from `stack.yaml`
(`deployment.cloud.*`) and credentials/region from `.env`
(`AZURE_SUBSCRIPTION_ID`, `AZURE_LOCATION`). One VM, one NSG, one data disk.

## What it creates

- A resource group (`AZURE_RESOURCE_GROUP`, default `llm-stack-rg`)
- An NC/ND-series GPU VM (`deployment.cloud.instance_type`, default
  `Standard_NC24ads_A100_v4`) using the `microsoft-dsvm:ubuntu-hpc:2204:latest`
  marketplace image (NVIDIA driver + Docker + NVIDIA Container Toolkit
  preinstalled — cloud-init just confirms them, no reboot needed)
- A network security group allowing **only**: 22 (SSH, restrict with
  `AZURE_SSH_SOURCE_IP`), and `stack.yaml`'s `http_port`/`https_port`
  (default 80/443) from anywhere
- A managed data disk sized `deployment.cloud.disk_size_gb` (default 200GB),
  mounted at `<repo>/data` on the VM (this is where models, Postgres,
  Grafana, etc. all live per the compose stack)
- Optionally, an Azure DNS A record if `AZURE_DNS_ZONE` is set

## Usage

```bash
# from your local clone, with az CLI installed and `az login` already done
cp .env.example .env   # fill in AZURE_SUBSCRIPTION_ID, AZURE_LOCATION, etc.
REPO_URL=https://github.com/you/llm-stack.git ./deploy/azure/provision.sh
```

`REPO_URL` is required — it's what the VM clones on boot. It is not a
secret so it's fine to pass on the command line or export it.

The script is idempotent: rerunning it reuses an existing resource group,
NSG, or VM instead of failing.

### After provisioning

cloud-init cannot safely pull your `.env`/`stack.yaml` (they contain
secrets), so the script prints an `scp` command to push them up, then SSH in
and run the normal flow:

```bash
scp .env stack.yaml azureuser@<public-ip>:/opt/llm-stack/llm-stack/
ssh azureuser@<public-ip>
cd /opt/llm-stack/llm-stack
./llmstack preflight && ./llmstack render && ./llmstack up
./llmstack test
```

### Teardown

```bash
./deploy/azure/teardown.sh          # prompts for confirmation
./deploy/azure/teardown.sh --yes    # skip confirmation (e.g. CI)
```

Deletes the whole resource group — VM, disks, NIC, public IP, NSG all go
with it. If you put other resources in `AZURE_RESOURCE_GROUP`, use a
dedicated resource group instead (set `AZURE_RESOURCE_GROUP` before
provisioning).

## Cost notes (check current pricing — these change)

Rough **on-demand, pay-as-you-go** US pricing as of early 2025; always check
the [Azure GPU VM pricing page](https://azure.microsoft.com/pricing/details/virtual-machines/linux/)
for your region before committing:

| SKU | GPUs | Approx $/hr (pay-as-you-go) |
|---|---|---|
| `Standard_NC24ads_A100_v4` | 1x A100 80GB | ~$3.70/hr |
| `Standard_NC48ads_A100_v4` | 2x A100 80GB | ~$7.35/hr |
| `Standard_NC96ads_A100_v4` | 4x A100 80GB | ~$14.70/hr |
| `Standard_NDm_A100_v4` (8x) | 8x A100 80GB | ~$32+/hr |
| `Standard_NC10is_H100` / `ND_H100_v5` family | H100 | significantly more; quota-gated in most regions |

Reserved instances / savings plans cut this substantially for long-running
deployments. GPU SKUs also often require a quota increase request before
your subscription can launch one — request this ahead of time in the Azure
portal (Quotas blade) to avoid a surprise `provision.sh` failure.

Don't forget the data disk (~$0.10-0.20/GB-month for standard/premium SSD)
and egress bandwidth charges — inference responses streamed to many clients
can add up.
