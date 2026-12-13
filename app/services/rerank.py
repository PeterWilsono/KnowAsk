"""精排：把召回的一批候选重新打分，只留最相关的几条。

两种模式：
- 配置了 rerank 接口（如 bge-reranker-v2-m3）时调用 cross-encoder，
  它把「问题 + 段落」拼在一起过一遍模型，能看懂"问的是期限还是金额"这类意图，
  比单纯的关键词重合准得多。
- 没配置时用启发式打分，不依赖外部服务也能跑：
  关键词覆盖率 + 章节意图匹配 + 数字精确命中 + 主题命中 + 标题命中。

阈值（refuse_threshold）就是防"硬答"的闸门：精排最高分都低于阈值，
说明库里确实没有能回答这个问题的内容，直接说"资料未提及"，不要让模型编。
"""
from __future__ import annotations

import re

import httpx

from ..config import Settings
from . import domains
from .query import STOPWORDS, SYNONYMS
from .retrieval import tokenize

# 问题里的说法 → 对应章节。命中就给这一节加分。
# 通用章节（流程/制度/费用/时间/合同…）永远在；行业章节（用法用量、不良反应…）
# 放在 domains.py 的领域包里，按库内容自动加载。
# 这里不再在 import 时把词表拷成常量：知识库换了、行业包变了，下一次打分就要用新表。
# 表本身在 domains 里按"启用集合"缓存，取一次是字典查表，不打紧。

# 口语 → 书面语的别名表、停用词表现在统一放在 query.py（再由 domains.py 分领域）：
# 检索侧和精排侧必须用同一张表，否则会出现"精排认得出「犯困≈嗜睡」、
# 但召回根本没捞到那段"的错位。
_SYNONYMS = SYNONYMS   # 兼容旧引用
_STOPWORDS = STOPWORDS

_NUM = re.compile(r"\d+(?:\.\d+)?")
# 提问里常有全角数字（「０.５克」），不归一化就跟原文的 0.5 对不上
_FULLWIDTH = str.maketrans("０１２３４５６７８９．", "0123456789.")
# 「第 8 页」「P12」这种页码不是章节名，拿它跟问题比字面永远不会命中，
# 还会让动态匹配误以为"这节跟问题无关"
_PAGE_ONLY = re.compile(r"^(第\s*\d+\s*页|page\s*\d+|p\.?\s*\d+)$", re.I)


def _section_overlap(tokens: list[str], section: str) -> float:
    """问题的实词有多少落在章节名里。

    为什么要有这一条：预置的章节词表只覆盖想到的行业，用户上传的
    「儿童用药」「术后随访」「结算方式」永远列不全。章节名本来就是作者
    写好的小标题，问题与它对得上，说明这一段大概率就是答案所在。
    这条规则不看行业、不看语言习惯，任何资料都自动适用，代价只是一次子串判断。
    """
    if not section or len(section) > 40 or _PAGE_ONLY.match(section.strip()):
        return 0.0
    hits = sum(1 for t in tokens if len(t) >= 2 and t in section)
    if not hits:
        return 0.0
    # 分母取 2~4：一句话只有一两个实词时（「结局」），一个命中就该算强信号
    return min(1.0, hits / max(2, min(len(tokens), 4)))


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
        # 口语词补一层书面语，只增不改，避免"报销"整句匹配不上"费用结算"
        for cue, synonyms in domains.synonyms().items():
            if cue in query:
                tokens.extend(s for s in synonyms if s not in tokens)
        cover = (
            sum(1 for t in tokens if t in text) / len(tokens) if tokens else 0.0
        )

        sec_hit = 0.0
        chunk_section = getattr(chunk, "section", "") or ""
        # 只吃"这份资料自己那个行业"的章节词：医药段落不会因为库里另有 AI 资料
        # 就拿到 AI 的章节加分；判不出行业的资料只吃通用词，宁少不错。
        section_table = domains.section_intent(getattr(chunk, "domain", "") or "")
        # ① 预置章节意图：章节名通常是「接口与兼容性」这种复合词，用包含关系匹配，
        #    通用资料的标题才不会因为多两个字就完全不生效
        for section, cues in section_table.items():
            if chunk_section and section in chunk_section and any(c in query for c in cues):
                sec_hit = 1.0
                break
        # ② 动态匹配：问题里的实词直接落在章节名上，不管这个词是不是预置的
        if sec_hit < 1.0:
            sec_hit = max(sec_hit, _section_overlap(tokens, chunk_section))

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