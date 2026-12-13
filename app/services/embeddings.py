"""OpenAI 兼容 Embedding 接口封装（httpx）。失败时返回 None，不阻塞主流程。"""
from __future__ import annotations

from ..config import Settings

_BATCH = 16


class EmbeddingClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return self.settings.embedding_enabled

    def _embed_batch(self, texts: list[str]) -> list[list[float] | None]:  # pragma: no cover - 真实网络调用，CI 中不测
        import httpx  # 延迟：启动时不联网，省一秒导入

        url = self.settings.effective_embedding_base + "/embeddings"
        headers = {"Authorization": f"Bearer {self.settings.effective_embedding_key}"}
        payload = {"model": self.settings.embedding_model, "input": texts}
        try:
            resp = httpx.post(url, json=payload, headers=headers, timeout=60)
            resp.raise_for_status()
            data = resp.json()["data"]
            return [item["embedding"] for item in data]
        except (httpx.HTTPError, KeyError, ValueError):
            return [None] * len(texts)

    def embed_many(self, texts: list[str]) -> list[list[float] | None]:
        if not self.enabled or not texts:
            return [None] * len(texts)
        out: list[list[float] | None] = []
        for i in range(0, len(texts), _BATCH):
            out.extend(self._embed_batch(texts[i : i + _BATCH]))
        return out

    def embed_query(self, text: str) -> list[float] | None:
        return self.embed_many([text])[0]