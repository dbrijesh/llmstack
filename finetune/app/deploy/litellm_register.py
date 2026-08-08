"""Registers a freshly hot-loaded LoRA adapter as a selectable model in
LiteLLM, matching the same `litellm_params` shape the static model list uses
(gateway/litellm/litellm-config.yaml.j2: `model: openai/<served_name>`,
`api_base: http://<service>:8000/v1`) -- here the "served name" is the
lora_name just registered with vLLM via deploy/vllm_lora.py, and api_base
points at the *base model's own* running container (the adapter is hosted
alongside the base weights, not a separate deployment).

store_model_in_db: true is already set in litellm-config.yaml.j2, so a
model registered here survives a later `./llmstack render` + restart.
"""
import httpx

from app.settings import settings


def _headers() -> dict:
    return {"Authorization": f"Bearer {settings.LITELLM_MASTER_KEY}"}


async def register_model(model_name: str, lora_name: str) -> None:
    payload = {
        "model_name": model_name,
        "litellm_params": {
            "model": f"openai/{lora_name}",
            "api_base": f"{settings.base_model_url}/v1",
            "api_key": "not-needed",
        },
        "model_info": {
            "base_model": settings.BASE_MODEL_ID,
            "finetuned": True,
        },
    }
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{settings.LITELLM_BASE_URL}/model/new", json=payload, headers=_headers())
        resp.raise_for_status()


async def deregister_model(model_name: str) -> None:
    """Best-effort cleanup -- LiteLLM's /model/delete needs the DB-assigned
    model id, not the model_name, so this looks it up via /model/info first.
    Used only for manual removal; never called on the normal success path."""
    async with httpx.AsyncClient(timeout=30) as client:
        info = await client.get(f"{settings.LITELLM_BASE_URL}/model/info", headers=_headers())
        info.raise_for_status()
        for m in info.json().get("data", []):
            if m.get("model_name") == model_name:
                db_id = m.get("model_info", {}).get("id")
                if db_id:
                    resp = await client.post(
                        f"{settings.LITELLM_BASE_URL}/model/delete",
                        json={"id": db_id},
                        headers=_headers(),
                    )
                    resp.raise_for_status()
                return
