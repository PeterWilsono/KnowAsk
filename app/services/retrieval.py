"""混合检索：BM25 + 向量，用 RRF（倒数排名融合）合并。

为什么用 RRF 而不是加权相加：BM25 分数没有固定上限，余弦在 -1~1，
两者直接相加时权重会被分数量纲带偏（本项目早先做了 min-max 归一化来缓解，
但归一化对异常值敏感，且每次都要重算）。RRF 只看名次：
    score = Σ 1 / (k + rank)，k 取 60
天然免疫量纲差异，也不需要调权重。

小语料（几千块以内）直接全量载入内存计算，简单可靠；
语料变大后可平滑替换为向量数据库 / 倒排索引，检索接口不变。
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Chunk, DocDigest, Document
from . import domains

_TOKEN_OK = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
_CJK_ONLY = re.compile(r"^[\u4e00-\u9fff]+$")
_LEXICON_PATH = Path(__file__).resolve().parents[2] / "data" / "lexicon.txt"
_LEXICON_LOADED = False
_JIEBA: Any = None


def _jieba():
    """jieba 只在真正要分词时才导入。

    它自带 pkg_resources 和一套前缀词典，导入就要 1.4 秒、建词典再 0.7 秒。
    启动时没人需要分词，把它压在第一次检索上（第一次提问多等半秒，无感），
    双击到看见界面这段时间能省下两秒多。
    """
    global _JIEBA
    if _JIEBA is None:
        import jieba as _mod

        _JIEBA = _mod
    return _JIEBA


def _load_lexicon() -> None:
    """把领域词表塞进 jieba，避免专有名词被切碎（「知识库」不该切成「知识 / 库」）。"""
    global _LEXICON_LOADED
    if _LEXICON_LOADED:
        return
    jieba = _jieba()
    if _LEXICON_PATH.exists():
        for line in _LEXICON_PATH.read_text(encoding="utf-8").splitlines():
            word = line.strip()
            if word and not word.startswith("#"):
                jieba.add_word(word, freq=20000)
    _LEXICON_LOADED = True


def add_words(words) -> None:
    """把当前库里的产品名/项目名教给分词器，避免「示例必利」被切成「示例 / 必利」。

    只认 2~12 个汉字：英文名、型号、带数字的编号本来就不会被切坏，
    塞进去反而占内存。换库时旧词留着也无害——只是多认几个词。
    """
    _load_lexicon()
    jieba = _jieba()
    for word in words:
        word = (word or "").strip()
        if 2 <= len(word) <= 12 and _CJK_ONLY.match(word):
            jieba.add_word(word, freq=20000)


def tokenize(text: str, patch_single: bool = False) -> list[str]:
    """分词；patch_single=True 时给被切碎的中文单字补两字组合。

    通用知识库里很多人会问三五个字的短问题（「年假几天」「功耗多少」），
    jieba 在没有上文时会把「年假」切成「年 / 假」，于是整句检索不到
    「年假规定」这一节。补丁只在查询侧打开：资料正文按正常分词建索引，
    查询里多出来的两字组合用来把碎掉的词找回来，不会污染 BM25 的统计。
    """
    _load_lexicon()
    raw = _jieba().lcut_for_search(text.lower())
    tokens = [t for t in raw if _TOKEN_OK.search(t)]
    if not patch_single:
        return tokens

    extra: list[str] = []
    run = ""
    for t in raw:
        if len(t) == 1 and _CJK_ONLY.match(t):
            run += t
            continue
        if len(run) >= 2:
            extra += [run[i:i + 2] for i in range(len(run) - 1)]
        run = ""
    if len(run) >= 2:
        extra += [run[i:i + 2] for i in range(len(run) - 1)]
    return tokens + extra


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: int
    document_name: str
    text: str
    score: float
    section: str = ""
    product: str = ""
    category: str = ""
    parent_text: str = ""
    rank_score: float = 0.0  # 精排分 + 召回名次（0~1），前端展示与排序用
    # 纯精排分（不含召回名次）。拒答阈值只认它，口径和 50 题网格搜索时一致
    model_score: float = 0.0
    # 为了讲清上下文而补进来的同份资料的其他段落（不是直接命中），
    # 前端出处里标成"上下文"，不显示一个低得吓人的相关度
    is_context: bool = False
    # 资料级备注（用户写在文件上的一句话），拼进给模型的参考资料里
    document_note: str = ""
    # 这份资料判定的行业包（"" = 通用）。段落打分只吃自己这份资料的包，
    # 医药段落不会因为库里另有 AI 资料而拿到 AI 的章节加分。
    domain: str = ""


@dataclass
class SearchOutcome:
    top: list["RetrievedChunk"]
    recall: list["RetrievedChunk"]
    rewritten: str
    drugs: set[str]  # 识别出的「主题」（库里资料的主题名，如某份手册/某个产品）
    refused: bool = False
    refuse_reason: str = ""
    clarify_options: list[str] | None = None  # 主语不明时，给用户点选的主题
    # 概览式提问（「这份资料整体讲什么」）：给模型的是整份资料的抽样段落，
    # 不是"命中段落"，答案形态是概括而不是摘抄。
    overview: bool = False
    # 选的分类里压根没有资料：这不是"库里没有这个知识点"，而是"范围没圈对"，
    # 调用方要保留正经的提示，不该拿通用知识糊过去
    scope_empty: bool = False
    # 证据强度（照 CRAG 的三档裁剪成两档 + 拒答）：
    # direct = 检索到了直接相关的段落，正常答；
    # weak   = 只有沾边的段落，或者话题能锚定到某份资料但字面对不上——
    #          这时不拒答，让模型按资料做"有依据的推断"，并写明原文没直接写。
    evidence: str = "direct"
    # weak 时锚定到的资料 id，供日志/前端显示"依据的是哪份"
    anchored: list[int] | None = None


# 问"整体讲什么"的说法。这类问题跟正文没有字面重叠，
# 靠关键词检索永远召不回对应的资料（问「小说讲了什么」，
# 奇幻小说正文里一个"小说"字都不会有）。
_OVERVIEW_RE = re.compile(
    r"讲的是什么|讲的什么|讲了什么|讲的啥|讲什么|讲啥|主要讲|都在讲|都讲|"
    r"什么内容|内容是什么|主要内容|大概内容|整体内容|概述|概括|总结|简介|"
    r"什么故事|什么剧情|剧情是|梗概|全文|脉络|说了什么|说的什么"
)
# 只问"整体"而不点名对象时，必须出现这类指代，才敢按概览处理，
# 否则「总结一下某药的减量规则」会被误判成要概括整份资料。
_WHOLE_DOC_RE = re.compile(
    r"这份|这篇|这本|这个文件|这个资料|这份资料|这些资料|这批资料|"
    r"全部资料|所有资料|整个知识库|知识库里|库里|这个分类|这类资料"
)
# 自带宽度的说法（"讲了什么""什么故事"），本身就说明要整篇；
# 而"总结""概述""概括"可能只是"总结一下这条规则"，归到弱词。
_STRONG_OVERVIEW_RE = re.compile(
    r"讲的是什么|讲的什么|讲了什么|讲的啥|讲什么|讲啥|主要讲|都在讲|"
    r"什么内容|内容是什么|主要内容|大概内容|什么故事|什么剧情|剧情是|梗概"
)
# 弱词只有在同时出现"这份/这篇/整份"这类指代时才算要概括整篇，
# 否则「总结一下某药的用量」会被当成"概括整份资料"。
_WEAK_OVERVIEW_RE = re.compile(r"总结|概述|概括|简介|全文|脉络|说了什么|说的什么")


def _lcs_len(a: str, b: str) -> int:
    """最长公共子串长度。用来认「用户说的名字」和「文件名」是不是同一份。"""
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def _rrf(*score_arrays: np.ndarray, k: int = 60) -> np.ndarray:
    """倒数排名融合：每路按分数排出名次，score = Σ 1/(k+rank)。"""
    if not score_arrays:
        return np.zeros(0)
    n = len(score_arrays[0])
    out = np.zeros(n)
    for arr in score_arrays:
        ranks = np.empty(n, dtype=int)
        ranks[np.argsort(-arr)] = np.arange(n)
        out += 1.0 / (k + ranks)
    return out


class BM25:
    """Okapi BM25，k1=1.5，b=0.75。"""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.doc_len = [len(d) for d in docs]
        self.avg_len = (sum(self.doc_len) / self.n) if self.n else 0.0
        self.tf = [Counter(d) for d in docs]
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        self.idf = {
            term: math.log(1 + (self.n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(self.n)
        if not self.n:
            return out
        for term in query:
            idf = self.idf.get(term)
            if idf is None:
                continue
            for i, tf in enumerate(self.tf):
                freq = tf.get(term, 0)
                if not freq:
                    continue
                denom = freq + self.k1 * (
                    1 - self.b + self.b * self.doc_len[i] / (self.avg_len or 1)
                )
                out[i] += idf * freq * (self.k1 + 1) / denom
        return out


class Retriever:
    """从数据库加载全部分块，构建 BM25 + 向量索引。入库/删除后调用 refresh。"""

    def __init__(
        self,
        refuse_threshold: float = 0.12,
        recall_k: int = 50,
        topic_guard: bool = False,
        structural_guard: bool = False,
    ):
        self.chunks: list[Chunk] = []
        self.doc_names: dict[int, str] = {}
        self.doc_meta: dict[int, tuple[str, str]] = {}
        # 每份资料的"话题标签"：解读页生成的类型 + 标签 + 分类。
        # 只用来判断"这句话是不是在说这份资料"，不喂给模型，所以不会污染答案。
        self.doc_keywords: dict[int, set[str]] = {}
        self.domain_packs: set[str] = set()
        # 逐份资料判定的行业（""=通用）。加成分按资料隔离，见 RetrievedChunk.domain
        self.doc_domains: dict[int, str] = {}
        self.domain_report: list[str] = []
        self.bm25 = BM25([])
        self.vec_matrix: np.ndarray | None = None
        self._has_vectors = False
        self.reranker = None  # 懒加载，避免与 rerank 模块循环导入
        # 索引导入是后台线程做的（启动不必等它）；有人抢在前面提问时，
        # search 在这儿等索引就绪，最多等 15 秒，不会把请求直接打死。
        self._ready = threading.Event()
        self._ready.set()
        self.refuse_threshold = refuse_threshold
        self.default_recall_k = recall_k
        # 这两道闸门原本是为栏目录固定的资料写的（库外主题、固定栏目缺失）。
        # 通用知识库没有固定栏目，默认关闭；需要时在 .env 里打开。
        self.topic_guard = topic_guard
        self.structural_guard = structural_guard

    def refresh(self, session: Session) -> None:
        rows = session.execute(
            select(Chunk, Document.name, Document.note).join(
                Document, Chunk.document_id == Document.id
            )
        ).all()
        self.chunks = [r[0] for r in rows]
        self.doc_names = {r[0].document_id: r[1] for r in rows}
        # 文件名和备注都能帮检索定位：用户在备注里写「2026 版预算」，
        # 问「2026 预算」时这份资料应该被顶上来，哪怕正文里没这几个字。
        self.doc_meta = {r[0].document_id: (r[1] or "", r[2] or "") for r in rows}

        # 每份资料的话题标签：解读页已经生成过（类型 + 标签），顺手拿来当"这份资料在说什么"。
        # 用途只有一个：问题跟正文对不上时，判断它是不是在说这份资料，然后按这份资料推断。
        self.doc_keywords = {}
        try:
            digest_rows = session.execute(
                select(DocDigest.document_id, DocDigest.kind, DocDigest.tags)
            ).all()
        except Exception:  # noqa: BLE001 - 解读表还没建好也不该影响检索
            digest_rows = []
        for did, kind, tags in digest_rows:
            words: set[str] = set()
            if kind:
                words.add(str(kind))
            try:
                words.update(str(t) for t in json.loads(tags or "[]"))
            except (ValueError, TypeError):
                pass
            words.update(
                c.category for c in self.chunks if c.document_id == did and getattr(c, "category", "")
            )
            self.doc_keywords[did] = {
                w for w in words if len(w) >= 2 and w not in {"通用资料", "演示文稿", "正文"}
            }

        # 逐份资料判行业：文件名（3 倍）+ 解读标签（2 倍）+ 正文抽样（1 倍）。
        # 这么做的原因：库大了必然混行业，按"整个库一个行业"给分，会让医药资料
        # 吃到 AI 的章节加成、或者反过来；按资料隔离，认错一份也只错一份。
        samples: dict[int, list[str]] = {}
        for c in self.chunks:
            buf = samples.setdefault(c.document_id, [])
            if len(buf) < 2:
                buf.append((c.text or "")[:300])

        self.doc_domains = {}
        self.domain_report = []
        if not domains.env_is_auto():
            # 环境变量写死了领域包：按人说的来，不再猜（评测、排障就靠这个）
            forced = sorted(p for p in domains.active_packs() if p != domains.GENERAL)
            self.doc_domains = {did: (forced[0] if forced else "") for did in self.doc_names}
            self.domain_packs = set(domains.active_packs())
            logging.getLogger("app").info(
                "领域词表（人工指定）：%s", "、".join(domains.labels()) or "通用"
            )
        else:
            union: set[str] = set()
            for did, name in self.doc_names.items():
                packs, scores = domains.classify_doc(
                    name, "\n".join(samples.get(did, [])),
                    sorted(self.doc_keywords.get(did, set())),
                )
                primary = packs[0] if packs else ""
                self.doc_domains[did] = primary
                union.update(packs)
                if primary:
                    self.domain_report.append(
                        f"{name[:22]}→{domains.label_of(primary)}({scores.get(primary, 0)}分)"
                    )
            self.domain_packs = set(domains.set_active(union or {domains.GENERAL}))
            logging.getLogger("app").info(
                "领域词表：%s", "、".join(domains.labels()) or "通用"
            )
            logging.getLogger("app").info(
                "逐份判定：%s", "；".join(self.domain_report) or "全部按通用"
            )

        # 别名两路来：文件名（"××片-××"里的第二个名字），以及正文里写明的
        # 「商品名：××」「全称（简称）」。文件名没写商品名的资料（"产品培训手册"）
        # 靠第二路也能听懂员工嘴里的叫法。放在行业包判定之后：
        # 剥"盐酸/片/颗粒"要靠当前启用包的词表。
        aliases = domains.learn_aliases(list(self.doc_names.values()))
        body_texts: dict[int, str] = {}
        for c in self.chunks:
            buf = body_texts.get(c.document_id)
            if buf is None:
                body_texts[c.document_id] = (c.text or "")[:24000]
            elif len(buf) < 24000:
                body_texts[c.document_id] = buf + (c.text or "")
        aliases.update(
            domains.learn_aliases_from_texts(
                [(self.doc_names[did], t) for did, t in body_texts.items() if did in self.doc_names]
            )
        )
        domains.set_library_aliases(aliases)
        add_words(set(aliases) | set(aliases.values()))
        if aliases:
            logging.getLogger("app").info(
                "库内别名：%s",
                "、".join(f"{k}→{v}" for k, v in list(aliases.items())[:8]),
            )

        self.bm25 = BM25([tokenize(c.text) for c in self.chunks])

        vectors = []
        dim = None
        for c in self.chunks:
            vec = json.loads(c.embedding) if c.embedding else None
            if vec and dim is None:
                dim = len(vec)
            vectors.append(vec)
        if dim:
            mat = np.zeros((len(self.chunks), dim))
            for i, vec in enumerate(vectors):
                if vec and len(vec) == dim:
                    mat[i] = vec
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self.vec_matrix = mat / norms
            self._has_vectors = any(v for v in vectors)
        else:
            self.vec_matrix = None
            self._has_vectors = False
        self._ready.set()

    def refresh_async(self, session_factory) -> None:
        """启动时用：索引在后台建，界面和接口先开着。"""
        self._ready.clear()

        def work() -> None:
            try:
                with session_factory() as session:
                    self.refresh(session)
            except Exception:  # 索引坏了也要让程序能用，只是检索会空
                import logging

                logging.getLogger("app").exception("构建检索索引失败")
            finally:
                self._ready.set()

        threading.Thread(target=work, daemon=True, name="refresh-index").start()

    def products(self) -> set[str]:
        """库里现有的主题名，供查询理解判断"这个问题提到了哪份资料"。"""
        return {c.product for c in self.chunks if getattr(c, "product", "")}

    def categories(self) -> set[str]:
        return {c.category for c in self.chunks if getattr(c, "category", "")}

    def search(
        self,
        query: str,
        top_k: int = 4,
        query_vector: list[float] | None = None,
        restrict_products: set[str] | None = None,
        restrict_categories: set[str] | None = None,
        drop_question_words: bool = False,
    ) -> list[RetrievedChunk]:
        from .query import STOPWORDS, expand_terms

        # 索引还没建完就先等一下（正常情况窗口打开时已经建好了）
        if not self._ready.is_set():
            self._ready.wait(15)
        query = query.strip()
        if not query or not self.chunks:
            return []
        toks = tokenize(query, patch_single=True)
        # 口语 → 书面语（犯困→嗜睡）。以前这层只在精排做，召回捞不到原文用词，
        # 精排再准也够不着；补在查询侧才真正解决"换个说法就搜不到"。
        toks = expand_terms(query, toks)
        if drop_question_words:
            # 二次检索用：剥掉"多少/怎么/什么"这类词，只留实词，命中面更宽
            kept = [t for t in toks if t not in STOPWORDS]
            toks = kept or toks
        bm = self.bm25.scores(toks)

        use_vector = (
            query_vector is not None
            and self._has_vectors
            and self.vec_matrix is not None
            and len(query_vector) == self.vec_matrix.shape[1]
        )
        if use_vector:
            qv = np.asarray(query_vector, dtype=float)
            norm = np.linalg.norm(qv)
            vec = self.vec_matrix @ (qv / norm if norm else qv)
            combined = _rrf(bm, vec)
            # 两路都没命中（关键词零重叠、向量也不像）的不参与排序
            mask = (bm > 0) | (vec > 0.3)
        else:
            combined = _rrf(bm)
            mask = bm > 0

        # 用户选定的范围（分类 / 主题）先取交集；
        # 范围本身就窄的时候允许放宽"必须命中关键词"——否则「年假几天」
        # 这类口语问法会因为对不上原文的"带薪年休假"而被整段丢掉。
        relaxed: np.ndarray | None = None
        allow = np.ones(len(self.chunks), dtype=bool)   # 只要没被范围排除就算"允许出现"
        if restrict_categories:
            in_cat = np.array(
                [getattr(c, "category", "") in restrict_categories for c in self.chunks],
                dtype=bool,
            )
            mask = mask & in_cat
            allow = allow & in_cat
            relaxed = in_cat
        if restrict_products:
            in_topic = np.array(
                [getattr(c, "product", "") in restrict_products for c in self.chunks],
                dtype=bool,
            )
            mask = mask & in_topic
            allow = allow & in_topic
            relaxed = in_topic if relaxed is None else (relaxed & in_topic)

        if relaxed is not None and 0 < relaxed.sum() <= max(20, top_k * 5):
            mask = relaxed

        boost = self._meta_boost(query)
        meta_hit = (boost > 1.0) & allow
        combined = np.where(mask | meta_hit, combined, 0.0) * boost
        # 正文完全不提、但文件名/备注里写着的资料，给一点底分让它能进候选；
        # 量很小，顶不掉真正相关的段落，也不足以单独撑起一个答案。
        combined = combined + np.where(meta_hit, 0.015, 0.0)

        order = np.argsort(-combined)[:top_k]
        results = []
        for i in order:
            if combined[i] <= 0:
                continue
            c = self.chunks[i]
            results.append(
                RetrievedChunk(
                    chunk_id=c.id,
                    document_id=c.document_id,
                    document_name=self.doc_names.get(c.document_id, ""),
                    text=c.text,
                    score=round(float(combined[i]), 6),
                    section=getattr(c, "section", "") or "",
                    product=getattr(c, "product", "") or "",
                    category=getattr(c, "category", "") or "",
                    parent_text=getattr(c, "parent_text", "") or c.text,
                    document_note=self.doc_meta.get(c.document_id, ("", ""))[1],
                    domain=self.doc_domains.get(c.document_id, ""),
                )
            )
        return results

    def _meta_boost(self, query: str) -> np.ndarray:
        """文件名 / 备注命中查询词时，把这份资料的块整体抬高一点。

        正文里不会写"这是 2026 版预算表"，但用户会在备注里写。
        只做温和加权（1.35 倍），不改名次结构，也不会凭空造出命中。
        """
        boost = np.ones(len(self.chunks))
        if not self.doc_meta:
            return boost
        terms = {t for t in tokenize(query, patch_single=True) if len(t) >= 2}
        if not terms:
            return boost
        for i, c in enumerate(self.chunks):
            meta = self.doc_meta.get(c.document_id)
            if not meta:
                continue
            hay = (meta[0] + " " + meta[1]).lower()
            if any(t in hay for t in terms):
                boost[i] = 1.35
        return boost

    def _wrap(self, c, score: float = 0.0) -> "RetrievedChunk":
        return RetrievedChunk(
            chunk_id=c.id,
            document_id=c.document_id,
            document_name=self.doc_names.get(c.document_id, ""),
            text=c.text,
            score=round(float(score), 6),
            section=getattr(c, "section", "") or "",
            product=getattr(c, "product", "") or "",
            category=getattr(c, "category", "") or "",
            parent_text=getattr(c, "parent_text", "") or c.text,
            document_note=self.doc_meta.get(c.document_id, ("", ""))[1],
            domain=self.doc_domains.get(c.document_id, ""),
        )

    def _with_context(
        self, picked: list["RetrievedChunk"], query: str, whole_doc_max: int = 12, limit: int = 4
    ) -> list["RetrievedChunk"]:
        """把命中块的"上下文"补齐。

        为什么需要：问「55 平米够不够用」时，字面上跟「适用面积」一节没有任何重叠，
        检索永远排不上来；只把命中的「功率」一节给模型，它只能答"资料没提"。
        短资料（≤12 块，绝大多数手册、制度、说明）直接整份给；
        长资料只补前后邻居，避免把 500 页的 PPT 全塞进上下文。
        """
        if not picked:
            return picked
        by_doc: dict[int, list] = {}
        for c in self.chunks:
            by_doc.setdefault(c.document_id, []).append(c)

        seen = {c.chunk_id for c in picked}
        out = list(picked)
        # 只给"真的命中"的资料补上下文。分数很低的那几条本来就是被关键词
        # 顺带捞上来的，再给它补兄弟块，只会把出处列表撑成一堆不相关的东西。
        strong = [c for c in picked if c.model_score >= 0.25] or picked[:1]
        for c in strong:
            doc = by_doc.get(c.document_id) or []
            if not doc:
                continue
            if len(doc) <= whole_doc_max:
                extra = doc
            else:
                ids = [d.id for d in doc]
                if c.chunk_id not in ids:
                    continue
                pos = ids.index(c.chunk_id)
                extra = [doc[j] for j in (pos - 1, pos + 1) if 0 <= j < len(doc)]
            for sib in extra:
                if sib.id in seen or len(out) >= len(picked) + limit - 1:
                    continue
                seen.add(sib.id)
                wrapped = self._wrap(sib)
                wrapped.is_context = True
                # 补进来的块也要有个分，前端出处卡片的进度条才不会全是 0
                if self.reranker is not None:
                    wrapped.model_score = wrapped.rank_score = self.reranker.heuristic_score(
                        query, wrapped
                    )
                out.append(wrapped)
        return out

    def _overview_docs(self, question: str, scope: set[str]) -> list[int]:
        """判断这是不是"整体讲什么"的问题，是的话给出要概括的资料 id。

        三条路认对象，优先级从明确到宽泛：
        1. 问题里点了分类名（「小说」「论文」）→ 这个分类下的资料；
        2. 问题里报了文件名（说「遗忘的乐章」，文件名是「无名之城.docx」也认）；
        3. 只说了「这份资料 / 库里」这种整体指代 → 用当前选中分类，没选就是全库。
        三条都不成立就返回空，交回普通检索——不然「总结一下某药怎么减量」
        会被误当成"概括整份资料"。
        """
        if not _OVERVIEW_RE.search(question):
            return []
        # 只有"总结/概述"这种弱词，又没说"这份/这篇/整份"：
        # 「总结一下示例必利的用量」是要局部，不是要整篇。
        if not _STRONG_OVERVIEW_RE.search(question) and not _WHOLE_DOC_RE.search(question):
            return []

        cats = {c for c in self.categories() if c}
        hit_cats = {c for c in cats if c in question}
        if hit_cats:
            docs = {c.document_id for c in self.chunks if (c.category or "") in hit_cats}
            if docs:
                return sorted(docs)

        hit_docs: set[int] = set()
        for did, name in self.doc_names.items():
            if not name:
                continue
            stem = Path(name).stem
            if len(stem) < 3:
                continue
            if stem in question or _lcs_len(stem, question) >= max(4, int(len(stem) * 0.6)):
                hit_docs.add(did)
        if hit_docs:
            return sorted(hit_docs)

        # 用户已经把范围圈到某个分类里了，再问"讲的是什么"，
        # 就是让你讲这个分类里的东西——不必非说"这份资料"。
        if scope and _STRONG_OVERVIEW_RE.search(question):
            docs = {c.document_id for c in self.chunks if (c.category or "") in scope}
            if docs:
                return sorted(docs)

        if not _WHOLE_DOC_RE.search(question):
            return []
        if scope:
            return sorted(
                {c.document_id for c in self.chunks if (c.category or "") in scope}
            )
        return sorted({c.document_id for c in self.chunks})

    @staticmethod
    def _spread(chunks: list, n: int) -> list:
        """一份长资料里均匀挑 n 段：第一段必看（通常是开头/目录），
        其余按等步长撒到全文，保证首尾和中段都有，而不是只截前几段。"""
        if n <= 0 or not chunks:
            return []
        if len(chunks) <= n:
            return list(chunks)
        if n == 1:
            return [chunks[0]]
        rest = chunks[1:]
        step = (len(rest) - 1) / (n - 1)
        out = [chunks[0]]
        seen = {0}
        for i in range(n - 1):
            j = min(max(int(round(i * step)), 0), len(rest) - 1)
            if j in seen:
                continue
            seen.add(j)
            out.append(rest[j])
        return out

    def _overview(
        self, doc_ids: list[int], question: str, total_cap: int = 24
    ) -> list[RetrievedChunk]:
        """把要概括的资料切成"代表段落"交给模型。"""
        by_doc: dict[int, list] = {}
        for c in self.chunks:
            if c.document_id in doc_ids:
                by_doc.setdefault(c.document_id, []).append(c)
        if not by_doc:
            return []
        per = max(1, min(12, total_cap // len(by_doc)))
        out: list[RetrievedChunk] = []
        for did in sorted(by_doc):
            chunks = sorted(by_doc[did], key=lambda c: c.id)
            for c in self._spread(chunks, per):
                w = self._wrap(c)
                w.is_context = True
                if self.reranker is not None:
                    w.model_score = w.rank_score = self.reranker.heuristic_score(question, w)
                out.append(w)
        return out

    def _weak_material(
        self, anchor: list[int], question: str, cap: int = 12
    ) -> list[RetrievedChunk]:
        """证据弱时交给模型的材料：被问到的那份 + 同主题的其他份。

        只给一份，模型容易把一份资料的局限当成整个库的结论；
        同主题的多份放一起，它才能说"两份资料口径不同"或者"这份没写、那份写了"。
        """
        ids = list(anchor) + self._related_docs(anchor)
        return self._overview(ids, question, total_cap=cap)

    def _related_docs(self, docs: list[int], limit: int = 2) -> list[int]:
        """跟这几份资料"讲同一件事"的其他资料。

        依据还是解读标签/分类的重合：几份资料共享两个以上标签，基本就是同一主题
        （比如三份示例通窍的资料都带「示例通窍颗粒」「急性鼻窦炎」）。
        推断时把它们也放进来，比只盯着一份资料更接近"把库读一遍"。
        """
        if not docs or not self.doc_keywords:
            return []
        base: set[str] = set()
        for did in docs:
            base |= self.doc_keywords.get(did, set())
        if len(base) < 2:
            return []
        scored: list[tuple[int, int]] = []
        for did, words in self.doc_keywords.items():
            if did in docs or not words:
                continue
            overlap = len(base & words)
            if overlap >= 2:
                scored.append((overlap, did))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [did for _, did in scored[:limit]]

    def _anchor_docs(self, question: str) -> list[int]:
        """这句话是不是在说库里某一份资料？

        只认三种证据，不做语义猜测：
        1. 文件名出现在问题里（或八成以上重合）；
        2. 解读页给这份资料打的标签出现在问题里（"奇幻小说"→"小说"）；
        3. 分类名出现在问题里。

        用途：正文跟问题没有字面重叠时（"这个小说结局想说什么"），
        至少知道该拿哪份资料去推断，而不是回一句"材料里没有"。
        """
        if not question or not self.doc_keywords:
            return []
        # 这些词几乎每份资料都有，拿它们锚定只会把问题挂到错的资料上
        generic = {
            "产品", "培训", "市场", "系统", "管理", "客户", "数据", "分析",
            "报告", "方案", "服务", "平台", "内容", "功能", "团队", "项目",
            "业务", "合规", "推广", "销售", "医学", "内部", "使用", "综合",
        }
        scored: list[tuple[int, int]] = []
        for did, words in self.doc_keywords.items():
            hits = 0
            for word in words:
                if not word:
                    continue
                if word in question:  # 整个标签原样出现，最可靠
                    hits += 2
                    continue
                # 标签里的词出现在问题里（"奇幻小说" 里的"小说"）也算，但别拿通用词去凑
                for token in {t for t in tokenize(word) if len(t) >= 2 and t not in generic}:
                    if token in question:
                        hits += 1
                        break
            name = self.doc_names.get(did, "")
            stem = Path(name).stem if name else ""
            if len(stem) >= 3 and (
                stem in question
                or _lcs_len(stem, question) >= max(4, int(len(stem) * 0.6))
            ):
                hits += 2
            if hits:
                scored.append((hits, did))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [did for _, did in scored[:2]]

    def search_pipeline(
        self,
        question: str,
        history: list | None = None,
        top_k: int = 4,
        recall_k: int = 50,
        query_vector: list[float] | None = None,
        categories: list[str] | None = None,
    ) -> "SearchOutcome":
        """完整链路：改写 → 识别主题 → 限定范围召回 → 精排 → 阈值判断。

        categories 非空时只在选中的分类里检索（前端「检索范围」多选）。
        """
        from .drug_names import out_of_scope
        from .query import is_context_dependent, rewrite, structural_gap

        if self.reranker is None:
            from .rerank import Reranker

            self.reranker = Reranker()

        scope = {c for c in (categories or []) if c}
        if scope and not (scope & self.categories()):
            return SearchOutcome(
                [], [], question, set(),
                refused=True,
                refuse_reason="你选中的分类里还没有资料",
                scope_empty=True,
            )

        # "这份资料整体讲什么"跟正文没有任何字面重叠——问「小说讲了什么」，
        # 小说正文里一个"小说"都不会出现，靠相似度检索永远排不上来，
        # 反而会把关键词对得上的别的资料顶到最前面（问小说却答了论文）。
        # 这类问题直接换成"整份抽样"，不再走片段检索。
        overview_ids = self._overview_docs(question, scope)
        if overview_ids:
            picked = self._overview(overview_ids, question)
            if picked:
                return SearchOutcome(picked, [], question, set(), overview=True)

        known = self.products()
        rewritten, drugs = rewrite(question, history or [], known)

        # 闸门一（可选）：问的东西库里完全没有，直接说没有，不拿相近内容硬凑
        if self.topic_guard:
            stranger = out_of_scope(rewritten, known)
            if stranger:
                return SearchOutcome(
                    [], [], rewritten, drugs,
                    refused=True,
                    refuse_reason=f"知识库里没有「{stranger}」相关的资料",
                )

        # 闸门零：明显在指代上文、且上一轮确实提过某份资料 → 反问一句，
        # 别拿几份资料的内容拼答案。
        # 没有历史时不反问：「年假几天」「保修多久」这种短问句本身是完整的，
        # 早期版本会把它们误判成追问（只在栏目录固定的场景下成立）。
        if not drugs and is_context_dependent(question):
            from .query import detect_topics

            prev: set[str] = set()
            for msg in reversed(list(history or [])):
                role = msg.role if hasattr(msg, "role") else msg.get("role")
                if role != "user":
                    continue
                content = msg.content if hasattr(msg, "content") else msg.get("content", "")
                prev = detect_topics(content, known)
                if prev:
                    break
            if prev:
                return SearchOutcome(
                    [], [], rewritten, drugs,
                    refused=True,
                    refuse_reason="没听出你问的是哪一份资料里的内容",
                    clarify_options=sorted(prev),
                )

        if len(drugs) >= 2:
            # 对比题：每个对象单独召回再合并，保证两边都有证据
            per = max(2, top_k // len(drugs) + 1)
            recall: list[RetrievedChunk] = []
            for drug in sorted(drugs):
                recall.extend(
                    self.search(
                        rewritten, per, query_vector,
                        restrict_products={drug}, restrict_categories=scope or None,
                    )
                )
        else:
            recall = self.search(
                rewritten, recall_k, query_vector,
                restrict_products=drugs or None,
                restrict_categories=scope or None,
            )

        # 闸门二：精排最高分都低于阈值 → 库里没有能回答的内容。
        # 阈值只认 model_score（纯精排分）；rank_score 掺了召回名次，口径会漂。
        top = self.reranker.rerank(rewritten, recall, top_k)
        best = max((c.model_score for c in top), default=0.0)

        # 库里资料很少时（这里按块数算，≤20 块大约是一两份手册），
        # 检索的意义不大：整份交给模型判断，比"字面对不上就拒答"有用得多。
        # 用户问「55 平米够不够」，答案就在「适用面积」一节里，
        # 但这句话跟原文没有任何字面重叠，检索永远排不上来。
        pool = [
            c for c in self.chunks
            if not scope or (getattr(c, "category", "") or "") in scope
        ]
        tiny_library = 0 < len(pool) <= 20

        if not top:
            if not tiny_library:
                # 一条都没召回：先看这句话是不是在说库里某份资料（"这个小说结局"
                # 跟正文没有字面重叠，但说的是哪份资料是清楚的），是就整份抽样给它。
                anchor = self._anchor_docs(question)
                if anchor:
                    picked = self._weak_material(anchor, rewritten)
                    if picked:
                        return SearchOutcome(
                            picked, [], rewritten, drugs, evidence="weak", anchored=anchor
                        )
                return SearchOutcome([], [], rewritten, drugs, refused=True,
                                     refuse_reason="材料里没有能回答这个问题的内容")
            top = []
            for c in pool[:top_k]:
                w = self._wrap(c)
                w.model_score = w.rank_score = self.reranker.heuristic_score(rewritten, w)
                top.append(w)
            best = max((c.model_score for c in top), default=0.0)
        if best < self.refuse_threshold and not drugs and not tiny_library:
            # 二次机会：剥掉"多少/怎么"这类疑问词，只留实词再找一遍。
            # 很多误拒不是库里没有，而是问法和原文用词差太远（「犯困」vs「嗜睡」）。
            # 多花一次 BM25（几毫秒），换来少一次"资料里没有"的误伤。
            seen_ids = {c.chunk_id for c in recall}
            for extra in self.search(
                rewritten, recall_k, query_vector,
                restrict_products=drugs or None,
                restrict_categories=scope or None,
                drop_question_words=True,
            ):
                if extra.chunk_id not in seen_ids:
                    seen_ids.add(extra.chunk_id)
                    recall.append(extra)
            top = self.reranker.rerank(rewritten, recall, top_k)
            best = max((c.model_score for c in top), default=0.0)
            if best < self.refuse_threshold:
                # 还是没到"能直接答"的分。以前这里一刀拒答，用户看到的就是
                # "材料里没有"——哪怕库里明明有这份资料、只是问法跟原文对不上。
                # 现在照 CRAG 的三档：能锚定到某份资料，就拿它的原文抽样，
                # 让模型按资料做有依据的推断（evidence=weak），不再一句"没有"。
                # 锚定不上（连在说哪份资料都不知道）才拒答——那种情况下硬推就是幻觉。
                anchor = self._anchor_docs(question)
                if anchor:
                    picked = self._weak_material(anchor, rewritten)
                    if picked:
                        return SearchOutcome(
                            picked, recall, rewritten, drugs, evidence="weak", anchored=anchor
                        )
                return SearchOutcome([], recall, rewritten, drugs, refused=True,
                                     refuse_reason="材料里没有能回答这个问题的内容")

        # 闸门三（可选）：问的是资料里常见的固定栏目，而候选段落里根本没这个
        # 栏目 → 说明这份资料没写，直说没提。通用库里栏目不固定，默认关闭。
        if self.structural_guard:
            gap = structural_gap(rewritten, "".join(c.text for c in recall))
            if gap:
                return SearchOutcome(
                    [], recall, rewritten, drugs,
                    refused=True,
                    refuse_reason=f"这份材料没写「{gap}」",
                )

        # 低分块不在这里裁：试过按阈值裁，结果把「心脏安全性」这种写法特殊、
        # 字面对不齐但确实正确的段落连带兄弟块一起裁掉了（50 题掉到 49）。
        # 低相关度改为在前端出处处弱化展示，召回保持完整。
        top = self._with_context(top, rewritten)
        return SearchOutcome(top, recall, rewritten, drugs)