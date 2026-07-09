# Vast.ai deployment

Vast.ai rents out other people's GPU machines as containers, similar in
spirit to RunPod: there's no bare VM to install Docker on, so this script
runs an **inner Docker daemon** inside the rented instance, and the normal
`llm-stack` compose stack runs unmodified inside that. Treat this as more
experimental than the Azure/AWS scripts.

Prereq: `pip install vastai`, then `vastai set api-key $VASTAI_API_KEY` (the
provision/teardown scripts do this for you from `.env`).

## What it does

1. `vastai search offers` for a machine matching
   `deployment.cloud.instance_type` (interpreted as a Vast.ai `gpu_name`
   filter, e.g. `RTX_4090`, `A100_SXM4` — Vast.ai's naming uses underscores,
   check `vastai search offers --help` or the marketplace UI for exact
   names), `deployment.cloud.gpu_count`, and a max price
   (`VASTAI_MAX_PRICE`, $/hr, default `1.50`) — picks the cheapest match.
2. `vastai create instance` on that offer, with `deploy/vastai/onstart.sh`
   (REPO_URL substituted in) as the onstart script: installs/starts an inner
   dockerd + NVIDIA Container Toolkit, clones the repo.
3. Saves the instance id to `deploy/vastai/.state/instance_id` for
   `teardown.sh`.

## Ports — Vast.ai remaps everything, read this before setting stack.yaml

Unlike a normal cloud VM, Vast.ai does **not** give your container the port
numbers you asked for on the public internet — it remaps them to random
public ports on the host (`--direct` mode, used here, still remaps ports;
it just avoids Vast's own SSH jump-host proxy layer for a more direct
connection). After the instance is up, run:

```bash
vastai show instance <instance-id>
```

and read the port mapping table for the actual public port your
`stack.yaml` `https_port`/`http_port` landed on, and the actual SSH
host/port (also remapped). Set `stack.yaml`'s `stack.domain` to the
instance's public host and point clients at `<host>:<mapped-port>` instead
of the default 80/443. Vast.ai does not terminate TLS for you the way
RunPod's proxy does, so either set `stack.tls.mode: off` and put your own
TLS-terminating layer in front, or keep `self-signed`/`byo` and just accept
clients hit a non-standard port for HTTPS too.

## Usage

```bash
cp .env.example .env   # fill in VASTAI_API_KEY
pip install vastai
REPO_URL=https://github.com/you/llm-stack.git ./deploy/vastai/provision.sh
```

After the instance is up (script prints next steps):

```bash
vastai show instance <instance-id>   # get ssh_host / ssh_port and the port mapping table
scp -P <ssh-port> .env stack.yaml root@<ssh-host>:/workspace/llm-stack/
ssh -p <ssh-port> root@<ssh-host>
cd /workspace/llm-stack
./llmstack preflight && ./llmstack render && ./llmstack up
```

### Teardown

```bash
./deploy/vastai/teardown.sh                 # uses .state/instance_id, prompts for confirmation
./deploy/vastai/teardown.sh <instance-id>   # explicit instance id
```

## Cost notes (check current pricing — these change)

Vast.ai is a spot marketplace — prices vary continuously by host and demand,
which is the whole point (usually noticeably cheaper than the big clouds
for the same GPU, in exchange for less durability guarantee: hosts can be
less reliable and instances can be interrupted). Rough **on-demand**
ballpark $/hr as of early 2025, check
[Vast.ai's console](https://cloud.vast.ai/) for live pricing in your search:

| GPU | Approx $/hr (on-demand) |
|---|---|
| RTX 3090 24GB | ~$0.15-0.35/hr |
| RTX 4090 24GB | ~$0.30-0.55/hr |
| A100 SXM4 80GB | ~$0.70-1.30/hr |
| H100 SXM 80GB | ~$1.80-2.80/hr |

Set `VASTAI_MAX_PRICE` conservatively and re-run if `provision.sh` finds
nothing — the search intentionally fails closed rather than silently
picking something expensive.
