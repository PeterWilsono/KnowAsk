"""大模型设置接口：读取 / 保存 / 测试连通性 / 清除 Key。

界面只让用户填一个 Key，其余选项都由 providers.py 的预设带出来。
这里的关键约束：
- 任何响应都不回显完整 Key，只有掩码；
- 保存即热生效（改的是同一份 Settings 对象，LLMClient 持有它的引用）；
- 「测试连接」可以在保存前先试，不落盘。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..config import Settings
from ..services.llm import LLMClient, chat_url
from ..services.providers import (
    DEFAULT_PROVIDER,
    default_model,
    get_provider,
    guess_provider,
    providers_public,
)
from .deps import get_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])

MASK = "••••••"


class SettingsPatch(BaseModel):
    provider: str | None = None
    api_key: str | None = Field(default=None, description="留空表示不修改")
    model: str | None = None
    thinking: str | None = None
    base_url: str | None = None


def _state(settings: Settings) -> dict:
    provider = settings.provider or guess_provider(settings.llm_base_url) or DEFAULT_PROVIDER
    return {
        "provider": provider,
        "base_url": settings.llm_base_url,
        "model": settings.llm_model,
        "thinking": settings.thinking,
        "key_saved": bool(settings.llm_api_key),
        "masked_key": settings.masked_key,
        "ready": not settings.mock_llm,
        "mock": settings.mock_llm,
        "chat_url": chat_url(settings.llm_base_url),
        "providers": providers_public(),
    }


def _normalize(patch: SettingsPatch, settings: Settings) -> dict:
    """把界面提交的一项改动，补全成一份可以直接落盘的配置。"""
    data: dict = {}
    provider_id = patch.provider or settings.provider or guess_provider(settings.llm_base_url)
    preset = get_provider(provider_id)

    if patch.provider:
        data["provider"] = provider_id
        # 换平台时若用户没手填地址，就用该平台的预设地址与默认模型
        if preset and preset["base_url"]:
            data["base_url"] = preset["base_url"]
            if not patch.model and not patch.base_url:
                data["model"] = default_model(provider_id)
    if patch.base_url is not None:
        data["base_url"] = patch.base_url.strip()
    if patch.model is not None:
        data["model"] = patch.model.strip()
    if patch.thinking is not None:
        data["thinking"] = patch.thinking
    if patch.api_key is not None:
        key = patch.api_key.strip()
        # 前端把掩码原样提交回来时，视为「不修改」
        if MASK not in key:
            data["api_key"] = key
    return data


@router.get("")
def read_settings(settings: Settings = Depends(get_settings)):
    return _state(settings)


@router.put("")
def write_settings(patch: SettingsPatch, settings: Settings = Depends(get_settings)):
    data = _normalize(patch, settings)
    if not data:
        return _state(settings)
    if data.get("base_url") == "" and data.get("provider") == "custom":
        return {"ok": False, "error": "选择「其他 / 自建」时必须填写接口地址", **_state(settings)}
    settings.save(data)
    return {"ok": True, **_state(settings)}


@router.post("/test")
def test_settings(patch: SettingsPatch, settings: Settings = Depends(get_settings)):
    """保存前试一次连通性：用「现有配置 + 本次改动」发一个 1 token 的请求。"""
    trial = Settings()
    trial.apply(_normalize(patch, settings))
    if trial.provider == "ollama" and not trial.llm_api_key:
        trial.llm_api_key = "ollama"
    if not trial.llm_model and trial.provider:
        trial.llm_model = default_model(trial.provider)
    ok, message, ms = LLMClient(trial).ping()
    return {"ok": ok, "message": message, "latency_ms": ms}


@router.delete("/key")
def clear_key(settings: Settings = Depends(get_settings)):
    settings.clear_key()
    return {"ok": True, **_state(settings)}
