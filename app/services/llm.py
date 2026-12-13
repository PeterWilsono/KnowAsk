"""大模型调用：OpenAI 兼容 /chat/completions 流式接口；未配置时走演示模式。

界面上用户只填一个 Key，其余（接口地址、模型名、思考档位）都由这里兜住：
- 地址容错：只填域名也能拼出正确的 /chat/completions
- 思考档位：不改接口参数（很多兼容服务不认 thinking 字段，传了会 400），
  只用 temperature + 一句系统提示控制，稳定可用
- 报错翻译：401 / 404 / 429 直接说人话，用户知道该改哪里
"""
from __future__ import annotations

import json
import re
import time
from typing import Iterator

# httpx 不在顶层导入：它连带 sniffio/httpcore 要占掉约 1 秒导入时间，
# 而启动时根本不会发请求。放到真正调用大模型的那几个函数里导，
# 打开软件少等一秒，第一次提问时那点开销淹没在网络往返里，察觉不到。

from ..config import Settings

DISCLAIMER = "以上内容由知识库检索生成，请以原始文件为准。"

# 这些模型自己会先思考，且不接受 temperature 参数，传了会被拒
_REASONING_MODEL_HINTS = ("reasoner", "-r1", "r1-", "qwq", "o1", "o3", "o4", "thinking")

_THINKING_NOTE = {
    "off": "回答尽量短，先给结论，不展开推理过程。",
    "auto": "",
    "deep": "先在内部把要点理清，再落笔；结论先行，再给依据，不要输出推理过程。",
}
_TEMPERATURE = {"off": 0.35, "auto": 0.2, "deep": 0.05}


def mock_stream(contexts: list[str]) -> Iterator[str]:
    """演示模式：不调用外部接口，把检索结果整理成带引用的摘要。"""
    yield "（演示模式：还没连接大模型，下面是检索到的原文。点右上角齿轮填一个 Key 就能切换）\n\n"
    if not contexts:
        yield "知识库中没有找到相关内容。请先在「知识库」页上传资料。\n"
        return
    for i, text in enumerate(contexts, 1):
        # 清理 Markdown 标记，演示摘要保持干净可读
        snippet = re.sub(r"[#>*`]", "", text)
        snippet = re.sub(r"\s+", " ", snippet).strip()
        if len(snippet) > 120:
            snippet = snippet[:120] + "…"
        yield f"- {snippet} [{i}]\n"
    yield "\n" + DISCLAIMER + "\n"


def chat_url(base_url: str) -> str:
    """把用户手填的地址补全成 /chat/completions。

    https://api.deepseek.com            → https://api.deepseek.com/v1/chat/completions
    https://ark.cn-beijing.volces.com/api/v3 → .../api/v3/chat/completions
    https://x.com/v1                    → https://x.com/v1/chat/completions
    """
    url = (base_url or "").strip().rstrip("/")
    if not url:
        return ""
    if url.endswith("/chat/completions"):
        return url
    if re.search(r"/v\d+$", url) or url.endswith("/api/v3"):
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


def is_reasoning_model(model: str) -> bool:
    name = (model or "").lower()
    return any(hint in name for hint in _REASONING_MODEL_HINTS)


def friendly_error(exc: Exception) -> str:
    """把 HTTP 异常翻成用户能照做的中文。"""
    import httpx  # 延迟导入：见文件头的说明

    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        detail = ""
        try:
            body = exc.response.json()
            detail = (
                body.get("error", {}).get("message")
                if isinstance(body.get("error"), dict)
                else body.get("message", "")
            ) or ""
        except Exception:  # noqa: BLE001 - 解析失败就当没有
            detail = (exc.response.text or "")[:160]
        mapping = {
            400: "请求被拒绝，多半是模型名不对或该模型不支持当前参数。",
            401: "API Key 无效或已过期，请回到设置里重新粘贴。",
            403: "这个 Key 没有调用该模型的权限，检查控制台里的模型开通情况。",
            404: "接口地址或模型名找不到。检查设置里的「接口地址」和「模型」。",
            429: "请求太频繁或额度用完，等一会儿再试，或换一个 Key。",
            500: "服务商内部错误，稍后重试。",
            502: "服务商网关错误，稍后重试。",
            503: "服务商暂时不可用，稍后重试。",
        }
        head = mapping.get(code, f"服务商返回 {code}。")
        return f"{head}（{detail[:120]}）" if detail else head
    if isinstance(exc, httpx.ConnectError):
        return "连不上接口地址：检查网络，或确认本机 Ollama 是否已启动。"
    if isinstance(exc, httpx.TimeoutException):
        return "请求超时：网络太慢，或模型响应过久。"
    return str(exc) or exc.__class__.__name__


class LLMClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    # ---------- 对外 ----------
    def stream_chat(self, messages: list[dict], contexts: list[str]) -> Iterator[str]:
        if self.settings.mock_llm:
            yield from mock_stream(contexts)
            return
        yield from self._real_stream(self._with_thinking(messages))

    def complete(self, messages: list[dict], max_tokens: int = 900,
                 temperature: float = 0.2, timeout: float = 90.0) -> str:
        """一次要完整结果（不流式）。解读资料时用：要的是结构化 JSON，不是打字效果。"""
        if self.settings.mock_llm:
            raise RuntimeError("还没连接大模型")
        url = chat_url(self.settings.llm_base_url)
        if not url:
            raise RuntimeError("还没填接口地址")
        body: dict = {
            "model": self.settings.llm_model,
            "messages": self._with_thinking(messages),
            "stream": False,
            "max_tokens": max_tokens,
        }
        if not is_reasoning_model(self.settings.llm_model):
            body["temperature"] = temperature
        import httpx

        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=15)) as client:
                resp = client.post(url, json=body, headers=self._headers())
                resp.raise_for_status()
                data = resp.json()
            return (data["choices"][0]["message"].get("content") or "").strip()
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(friendly_error(exc)) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(friendly_error(exc)) from exc
        except (KeyError, IndexError, ValueError) as exc:
            raise RuntimeError("接口返回的格式看不懂，换一个模型试试") from exc

    def ping(self, timeout: float = 20.0) -> tuple[bool, str, int]:
        """用最小请求探一次连通性：只发 1 个 token，不烧额度。"""
        url = chat_url(self.settings.llm_base_url)
        if not url:
            return False, "还没填接口地址", 0
        if self.settings.provider == "ollama" and not self.settings.llm_api_key:
            self.settings.llm_api_key = "ollama"
        if not self.settings.llm_api_key:
            return False, "还没填 API Key", 0
        if not self.settings.llm_model:
            return False, "还没选模型", 0
        payload = {
            "model": self.settings.llm_model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "stream": False,
        }
        started = time.perf_counter()
        import httpx

        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=8)) as client:
                resp = client.post(url, json=payload, headers=self._headers())
                resp.raise_for_status()
            ms = int((time.perf_counter() - started) * 1000)
            return True, f"连接正常 · {self.settings.llm_model} · {ms}ms", ms
        except Exception as exc:  # noqa: BLE001 - 全部翻译成人话
            ms = int((time.perf_counter() - started) * 1000)
            return False, friendly_error(exc), ms

    # ---------- 内部 ----------
    def _headers(self) -> dict:
        key = self.settings.llm_api_key
        if self.settings.provider == "ollama" and not key:
            key = "ollama"
        return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def _with_thinking(self, messages: list[dict]) -> list[dict]:
        note = _THINKING_NOTE.get(self.settings.thinking, "")
        if not note:
            return messages
        result = [dict(m) for m in messages]
        if result and result[0].get("role") == "system":
            result[0]["content"] = result[0]["content"] + "\n\n" + note
        else:
            result.insert(0, {"role": "system", "content": note})
        return result

    def _real_stream(self, messages: list[dict]) -> Iterator[str]:  # pragma: no cover - 真实网络调用，CI 中不测
        url = chat_url(self.settings.llm_base_url)
        payload = {
            "model": self.settings.llm_model,
            "messages": messages,
            "stream": True,
        }
        if not is_reasoning_model(self.settings.llm_model):
            payload["temperature"] = _TEMPERATURE.get(self.settings.thinking, 0.2)
            # 不传的话很多兼容服务默认只给 512~1024 个 token，回答会被硬截断
            payload["max_tokens"] = 2048
        import httpx

        try:
            with httpx.Client(timeout=httpx.Timeout(180, connect=15)) as client:
                with client.stream("POST", url, json=payload, headers=self._headers()) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            delta = json.loads(data)["choices"][0]["delta"]
                        except (KeyError, IndexError, ValueError):
                            continue
                        piece = delta.get("content")
                        if piece:
                            yield piece
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(friendly_error(exc)) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(friendly_error(exc)) from exc
