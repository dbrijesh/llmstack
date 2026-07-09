# RunPod deployment

RunPod pods are themselves containers, not VMs — there's no bare host to
SSH into and install Docker on. This script instead launches a pod that runs
an **inner Docker daemon** (Docker-in-Docker), inside which the normal
`llm-stack` compose stack runs unmodified. This is the realistic shape of a
RunPod deployment; treat it as more experimental than the Azure/AWS scripts.

`deploy/runpod/provision.sh` prefers `runpodctl` if it's installed
(`pip install runpodctl`), otherwise falls back to curl against RunPod's
REST API (`https://rest.runpod.io/v1`) using `RUNPOD_API_KEY` from `.env`.
Both paths are best-effort — RunPod's CLI flags and API shape have changed
before and may again; if `provision.sh` errors on an unrecognized flag,
check `runpodctl create pod --help` or RunPod's current API docs and adjust
the script (it's short and meant to be read, not trusted blindly).

## What it creates

- One GPU pod (`deployment.cloud.instance_type` doubles as the RunPod GPU
  type name, e.g. `NVIDIA A100 80GB PCIe`; `deployment.cloud.gpu_count` for
  GPU count), image `runpod/pytorch:...` by default (override with
  `RUNPOD_IMAGE`)
- A container disk (`RUNPOD_CONTAINER_DISK_GB`, default 50GB) and a volume
  (`RUNPOD_VOLUME_GB`, from `deployment.cloud.disk_size_gb`) mounted at
  `/workspace` — the repo is cloned there so models/Postgres/Grafana data
  (all under `<repo>/data`) land on the persistent volume automatically
- Ports 22/tcp and `stack.yaml`'s `http_port` exposed via RunPod's proxy

The pod ID is saved to `deploy/runpod/.state/pod_id` for `teardown.sh`.

## Persistent model cache: RunPod Network Volumes

A pod's container disk is ephemeral — it's wiped if you delete/recreate the
pod, but a **Network Volume** (RunPod's persistent storage product,
attached at pod creation and reusable across pods) is not. If you want
model weights to survive pod recreation independent of this pod's own
volume, create a Network Volume in the RunPod console first, then set:

```bash
RUNPOD_VOLUME_PATH=/workspace   # where the network volume mounts
```

and pass its ID however your `runpodctl`/API version expects (see RunPod's
docs — this varies by CLI version). The compose stack finds it automatically
since it looks for models at `<repo>/data/models` relative to wherever the
repo was cloned, which is inside `RUNPOD_VOLUME_PATH`.

## Ports, proxy, and TLS — read this before setting stack.yaml

RunPod does not give you a raw public IP/port by default — it proxies HTTP
traffic through URLs like `https://<pod-id>-<port>.proxy.runpod.net`, and
**terminates TLS itself** at the proxy. Practically, for a RunPod
deployment:

- Set `stack.tls.mode: off` (or `byo` if you have your own cert and want
  nginx to also speak TLS behind RunPod's proxy — usually unnecessary) in
  `stack.yaml`, so nginx serves plain HTTP internally.
- Set `stack.domain` to the RunPod proxy hostname, e.g.
  `<pod-id>-80.proxy.runpod.net`, or just hit the proxy URL directly without
  bothering with `stack.domain` for testing.
- SSH access goes through RunPod's proxy/port mapping too — run
  `runpodctl get pod <id>` (or check the console's "Connect" tab) for the
  actual SSH host/port to use, then `scp -P <port> ...` and
  `ssh -p <port> ...` as usual.

## Usage

```bash
cp .env.example .env   # fill in RUNPOD_API_KEY
pip install runpodctl   # optional but recommended
REPO_URL=https://github.com/you/llm-stack.git ./deploy/runpod/provision.sh
```

After the pod is running (script prints next steps):

```bash
scp -P <ssh-port> .env stack.yaml root@<ssh-host>:/workspace/llm-stack/
ssh -p <ssh-port> root@<ssh-host>
cd /workspace/llm-stack
./llmstack preflight && ./llmstack render && ./llmstack up
```

### Teardown

```bash
./deploy/runpod/teardown.sh              # uses .state/pod_id, prompts for confirmation
./deploy/runpod/teardown.sh <pod-id>     # explicit pod id
```

A Network Volume you attached survives pod termination — delete it
separately in the console if you're done with it.

## Cost notes (check current pricing — these change)

Rough **on-demand, Secure Cloud** pricing as of early 2025; always check
[RunPod's pricing page](https://www.runpod.io/pricing) — Community Cloud is
usually cheaper but less reliable/available:

| GPU | Approx $/hr |
|---|---|
| RTX A6000 48GB | ~$0.49-0.79/hr |
| RTX 4090 24GB | ~$0.44-0.69/hr |
| A100 80GB PCIe | ~$1.19-1.89/hr |
| H100 80GB PCIe | ~$2.49-3.49/hr |

Network Volume storage is billed separately, at a low per-GB-month rate,
whether or not a pod is currently attached to it. Stopped (but not
terminated) pods still bill for container disk/volume storage.
