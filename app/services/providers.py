"""大模型平台预设。

界面上的目标是「只让用户粘一个 Key」：平台、接口地址、模型名都从这里取，
用户看到的是「火山方舟 / 通义千问 / DeepSeek」这样的中文名字和一句人话说明。

以后要加平台，只改这个文件，前端会自动出现新卡片。
"""
from __future__ import annotations

from copy import deepcopy

PROVIDERS: list[dict] = [
    {
        "id": "ark",
        "name": "火山方舟",
        "tagline": "豆包系列，国内访问稳",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "key_url": "https://console.volcengine.com/ark",
        "key_hint": "在方舟控制台「API Key 管理」里创建",
        "key_required": True,
        "models": [
            {"id": "doubao-seed-1-6-250615", "label": "豆包 Seed 1.6", "note": "通用，推荐", "reasoning": True},
            {"id": "doubao-seed-1-6-flash-250615", "label": "豆包 Seed 1.6 Flash", "note": "最快，够用", "reasoning": False},
            {"id": "doubao-pro-32k", "label": "豆包 Pro 32K", "note": "长文稳定", "reasoning": False},
        ],
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "tagline": "便宜，中文好",
        "base_url": "https://api.deepseek.com/v1",
        "key_url": "https://platform.deepseek.com/api_keys",
        "key_hint": "在 DeepSeek 开放平台创建 API Key",
        "key_required": True,
        "models": [
            {"id": "deepseek-chat", "label": "DeepSeek Chat", "note": "日常问答", "reasoning": False},
            {"id": "deepseek-reasoner", "label": "DeepSeek Reasoner", "note": "会先想再答，慢一些", "reasoning": True},
        ],
    },
    {
        "id": "siliconflow",
        "name": "硅基流动",
        "tagline": "模型多，注册送额度",
        "base_url": "https://api.siliconflow.cn/v1",
        "key_url": "https://cloud.siliconflow.cn/account/ak",
        "key_hint": "在硅基流动控制台「API 密钥」里创建",
        "key_required": True,
        "models": [
            {"id": "Qwen/Qwen2.5-72B-Instruct", "label": "通义千问 2.5 72B", "note": "中文稳", "reasoning": False},
            {"id": "deepseek-ai/DeepSeek-V3", "label": "DeepSeek V3", "note": "性价比", "reasoning": False},
        ],
    },
    {
        "id": "dashscope",
        "name": "阿里百炼",
        "tagline": "通义千问官方接口",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "key_url": "https://bailian.console.aliyun.com/",
        "key_hint": "在百炼控制台创建 API-KEY",
        "key_required": True,
        "models": [
            {"id": "qwen-plus", "label": "通义千问 Plus", "note": "均衡", "reasoning": False},
            {"id": "qwen-turbo", "label": "通义千问 Turbo", "note": "快且便宜", "reasoning": False},
            {"id": "qwen-max", "label": "通义千问 Max", "note": "最强", "reasoning": False},
        ],
    },
    {
        "id": "moonshot",
        "name": "Kimi",
        "tagline": "长文档友好",
        "base_url": "https://api.moonshot.cn/v1",
        "key_url": "https://platform.moonshot.cn/console/api-keys",
        "key_hint": "在 Kimi 开放平台创建 API Key",
        "key_required": True,
        "models": [
            {"id": "kimi-latest", "label": "Kimi Latest", "note": "长文", "reasoning": False},
            {"id": "moonshot-v1-32k", "label": "Moonshot 32K", "note": "稳定", "reasoning": False},
        ],
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "tagline": "需要海外网络",
        "base_url": "https://api.openai.com/v1",
        "key_url": "https://platform.openai.com/api-keys",
        "key_hint": "在 OpenAI 平台创建 Secret Key",
        "key_required": True,
        "models": [
            {"id": "gpt-4o-mini", "label": "GPT-4o mini", "note": "便宜", "reasoning": False},
            {"id": "gpt-4o", "label": "GPT-4o", "note": "较强", "reasoning": False},
            {"id": "o4-mini", "label": "o4-mini", "note": "会先想再答", "reasoning": True},
        ],
    },
    {
        "id": "ollama",
        "name": "本机 Ollama",
        "tagline": "不联网，Key 随便填",
        "base_url": "http://127.0.0.1:11434/v1",
        "key_url": "https://ollama.com/download",
        "key_hint": "本机装好 Ollama 并 pull 一个模型；Key 填 ollama 即可",
        "key_required": False,
        "models": [
            {"id": "qwen2.5:7b", "label": "Qwen2.5 7B", "note": "本机跑", "reasoning": False},
            {"id": "llama3.1:8b", "label": "Llama 3.1 8B", "note": "本机跑", "reasoning": False},
        ],
    },
    {
        "id": "custom",
        "name": "其他 / 自建",
        "tagline": "OpenAI 兼容接口都行",
        "base_url": "",
        "key_url": "",
        "key_hint": "填服务商给的接口地址，一般以 /v1 结尾",
        "key_required": True,
        "models": [],
    },
]

DEFAULT_PROVIDER = "ark"


def get_provider(provider_id: str) -> dict | None:
    for item in PROVIDERS:
        if item["id"] == provider_id:
            return item
    return None


def providers_public() -> list[dict]:
    """给前端的版本：去掉任何服务端才需要的东西（目前没有，但留一层防止将来泄漏）。"""
    return deepcopy(PROVIDERS)


def default_model(provider_id: str) -> str:
    item = get_provider(provider_id)
    if not item or not item["models"]:
        return ""
    return item["models"][0]["id"]


def guess_provider(base_url: str) -> str:
    """老用户可能只在 .env 里配过 base_url，用域名猜回平台，界面上才有正确的卡片高亮。"""
    url = (base_url or "").lower()
    if not url:
        return ""
    for item in PROVIDERS:
        host = item["base_url"].replace("https://", "").replace("http://", "").split("/")[0]
        if host and host in url:
            return item["id"]
    return "custom"
