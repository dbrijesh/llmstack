"""Hot-loads a finished LoRA adapter into the already-running base-model
vLLM container via its runtime LoRA API. vLLM v0.25.1's base-model
container always gets VLLM_ALLOW_RUNTIME_LORA_UPDATING=1 + --enable-lora
when finetune.enabled (see scripts/render.py::_vllm_command), which exposes
POST /v1/load_lora_adapter on that same container's OpenAI-compatible port.

This exact endpoint's request/response contract has NOT yet been
hand-verified against the live deployment (the plan's Phase 0 spike) --
written from vLLM's documented dynamic-LoRA API. Verify with a throwaway
adapter before trusting this in a real run.
"""
import httpx

from app.settings import settings


async def load_lora_adapter(lora_name: str, adapter_path: str) -> None:
    url = f"{settings.base_model_url}/v1/load_lora_adapter"
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(url, json={"lora_name": lora_name, "lora_path": adapter_path})
        resp.raise_for_status()


async def unload_lora_adapter(lora_name: str) -> None:
    url = f"{settings.base_model_url}/v1/unload_lora_adapter"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(url, json={"lora_name": lora_name})
        resp.raise_for_status()
