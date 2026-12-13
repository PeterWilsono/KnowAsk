"""精排：把召回的一批候选重新打分，只留最相关的几条。

两种模式：
- 配置了 rerank 接口（如 bge-reranker-v2-m3）时调用 cross-encoder，
  它把「问题 + 段落」拼在一起过一遍模型，能看懂"问的是剂量"这类意图，
  比单纯的关键词重合准得多。
- 没配置时用启发式打分，不依赖外部服务也能跑：
  关键词覆盖率 + 章节意图匹配 + 数字精确命中 + 药品命中 + 标题命中。

阈值（refuse_threshold）就是防"硬答"的闸门：精排最高分都低于阈值，
说明库里确实没有能回答这个问题的内容，直接说"资料未提及"，不要让模型编。
"""
from __future__ import annotations

import re

import httpx

from ..config import Settings
from .query import STOPWORDS, SYNONYMS
from .retrieval import tokenize

# 问题里的说法 → 对应章节。命中就给这一节加分。
SECTION_INTENT: dict[str, tuple[str, ...]] = {
    # 资料里常见的结构章节。只有「章节名与意图名完全一致」时才加分，
    # 所以多写不冲突；没有对应章节的资料不受影响。
    "注意事项": ("注意", "小心", "提醒", "慎用", "限制", "禁止", "条件"),
    "规格": ("规格", "型号", "多少", "含量", "尺寸", "容量", "功率", "内存"),
    # —— 通用资料常见章节 ——
    "流程": ("流程", "步骤", "怎么走", "怎么办", "找谁", "审批", "提交", "办理"),
    "制度": ("制度", "规定", "政策", "要求", "允许", "禁止", "标准"),
    "费用": ("费用", "多少钱", "报销", "预算", "成本", "价格", "税率", "发票"),
    "时间": ("时间", "期限", "多久", "什么时候", "截止", "周期", "工作日"),
    "联系人": ("联系人", "负责人", "找谁", "对接", "电话", "邮箱", "谁负责"),
    "风险": ("风险", "注意什么", "坑", "问题", "影响", "失败", "异常"),
    "参数": ("参数", "规格", "配置", "性能", "功耗", "重量", "尺寸", "型号"),
    "兼容": ("兼容", "支持", "系统", "版本", "接口", "适配"),
    "售后": ("售后", "保修", "维修", "报修", "退换"),
    "住宿": ("住宿", "酒店", "房费", "每晚"),
    "交通": ("交通", "机票", "高铁", "打车", "差旅"),
}

# 口语 → 说明书的别名表、停用词表现在统一放在 query.py：
# 检索侧和精排侧必须用同一张表，否则会出现"精排认得出「犯困≈嗜睡」、
# 但召回根本没捞到那段"的错位。
_SYNONYMS = SYNONYMS   # 兼容旧引用
_STOPWORDS = STOPWORDS

_NUM = re.compile(r"\d+(?:\.\d+)?")
# 提问里常有全角数字（「０.５克」），不归一化就跟原文的 0.5 对不上
_FULLWIDTH = str.maketrans("０１２３４５６７８９．", "0123456789.")


def _same_value(a: str, b: str) -> bool:
    """0.50 和 0.5 是同一个数；原文写「5.0 克」、提问说「5 克」也该算命中。"""
    try:
        return float(a) == float(b)
    except ValueError:
        return False


class Reranker:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings
        self.remote_ready = bool(
            settings
            and settings.rerank_base_url
            and settings.rerank_model
            and (settings.rerank_api_key or settings.rerank_base_url)
        )

    # ---- 远程 cross-encoder ----
    def _remote_scores(self, query: str, texts: list[str]) -> list[float] | None:
        if not self.remote_ready:
            return None
        try:
            resp = httpx.post(
                f"{self.settings.rerank_base_url.rstrip('/')}/rerank",
                headers={"Authorization": f"Bearer {self.settings.rerank_api_key}"},
                json={
                    "model": self.settings.rerank_model,
                    "query": query,
                    "documents": texts,
                    "top_n": len(texts),
                },
                timeout=8.0,
            )
            resp.raise_for_status()
            data = resp.json()
            scores = [0.0] * len(texts)
            for item in data.get("results", []):
                idx = item.get("index")
                if idx is not None and 0 <= idx < len(texts):
                    scores[idx] = float(item.get("relevance_score", 0.0))
            return scores
        except Exception:
            return None

    # ---- 启发式 ----
    @staticmethod
    def heuristic_score(query: str, chunk) -> float:
        text = chunk.text
        tokens = [t for t in tokenize(query) if len(t) >= 2 and t not in _STOPWORDS]
        # 口语词补一层说明书用语，只增不改，避免"犯困"整句匹配不上"嗜睡"
        for cue, synonyms in _SYNONYMS.items():
            if cue in query:
                tokens.extend(s for s in synonyms if s not in tokens)
        cover = (
            sum(1 for t in tokens if t in text) / len(tokens) if tokens else 0.0
        )

        sec_hit = 0.0
        for section, cues in SECTION_INTENT.items():
            chunk_section = getattr(chunk, "section", "") or ""
            # 章节名通常是「接口与兼容性」这种复合词，用包含关系匹配意图名，
            # 通用资料的标题才不会因为多两个字就完全不生效
            if chunk_section and section in chunk_section and any(c in query for c in cues):
                sec_hit = 1.0
                break

        nums = _NUM.findall(query.translate(_FULLWIDTH))
        text_flat = text.translate(_FULLWIDTH)
        num_hit = 0.0
        if nums:
            text_nums = _NUM.findall(text_flat)
            hit = sum(
                1 for n in nums
                if n in text_flat or any(_same_value(n, t) for t in text_nums)
            )
            num_hit = hit / len(nums)

        product = getattr(chunk, "product", "")
        drug_hit = 1.0 if product and product in query else 0.0

        prefix = text.split("\n", 1)[0]
        prefix_hit = 1.0 if any(t in prefix for t in tokens) else 0.0

        return round(
            0.34 * cover + 0.30 * sec_hit + 0.16 * num_hit + 0.12 * drug_hit + 0.08 * prefix_hit,
            4,
        )

    def rerank(self, query: str, chunks: list, top_k: int) -> list:
        """打分并排序。

        排序分掺了 30% 的召回名次，但**不写进展示分**：
        光看覆盖率会出现"召回排 40 名的块，因为关键词碰巧覆盖满，一跃排第一"；
        掺上召回名次后，这种块最多挤进前排，顶不掉真正的第一名。
        展示分（rank_score）仍然只等于精排分，前端进度条、拒答阈值都还是原来的口径，
        不会出现"无关段落显示 36% 相关"这种虚高。
        权重 0.7/0.3 参照 WeKnora 的复合分（它 0.6/0.3/0.1，那 0.1 是网页来源权重，
        本地库没有网页，省掉）。
        """
        if not chunks:
            return []
        scores = self._remote_scores(query, [c.text for c in chunks])
        if scores is None:
            scores = [self.heuristic_score(query, c) for c in chunks]
        base_max = max((float(getattr(c, "score", 0.0) or 0.0) for c in chunks), default=0.0)
        base_max = base_max or 1.0
        ranked: list[tuple[float, int, object]] = []
        for chunk, score in zip(chunks, scores):
            model = round(float(score), 4)
            chunk.model_score = chunk.rank_score = model
            base = float(getattr(chunk, "score", 0.0) or 0.0) / base_max
            ranked.append((0.7 * model + 0.3 * base, chunk.chunk_id, chunk))
        # chunk_id 兜底：同分时顺序固定，换上换下可复现，也方便对比评测
        ranked.sort(key=lambda item: (-item[0], item[1]))
        return [c for _, _, c in ranked[:top_k]]