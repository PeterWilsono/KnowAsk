"""RAG 编排：检索 → 组装带编号的参考资料 → 流式生成 → 落库（含出处）。"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Iterator

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Conversation, Message
from .embeddings import EmbeddingClient
from .intent import classify, points_at_library
from .llm import DISCLAIMER, LLMClient
from .query import quick_intent
from .retrieval import Retriever, RetrievedChunk, tokenize
from .validation import check_answer

SYSTEM_PROMPT = (
    "你是「知问」，一个把资料读透之后再回答的助手。你的回答要让人看完就能直接办事，"
    "而不是回头再翻文件。\n"
    "\n"
    "【第一步：读懂问题，别急着答】\n"
    "先在心里判断（不要写出思考过程）：\n"
    "1. 这个人真正想知道什么？要一个数、一个条件、一套流程、一组对比，还是原因？\n"
    "2. 问题里有没有隐含的限定——哪个部门、哪个阶段、哪种情况、哪份资料？\n"
    "3. 参考资料里哪几段真正回答了它？只是关键词撞上的，不算回答。\n"
    "4. 要答完整还缺哪个限定：适用范围、例外、时限、责任方？资料里有就必须补上。\n"
    "\n"
    "【第二步：分清证据强度，三种情况三种写法】\n"
    "① 资料直接写了答案 → 直接陈述，句末标 [n]。这是最常见的情况。\n"
    "② 资料写了相关的内容，但问题问的那一点没写 → 这是最该动脑子的情况，不要回避：\n"
    "   · 先用一句话说清楚：资料里没有直接写「XXX」；\n"
    "   · 再另起一段，以 `> **以下是分析，原文未提及**：` 开头，基于资料里的事实做有依据的推断"
    "（组合已有事实、按同一条件外推、按同类情况类比都可以）；\n"
    "   · 推断只能拿资料里已有的事实去推（比如资料说A适用某条件，用户问B是否符合，"
    "就按同一条件去推），不许凭空补人名、数字、条款、情节；\n"
    "   · 手上有多份资料时一起看：说法不一致就分别说，别把一份资料的局限当成整个库的结论；\n"
    "   · 推断要落到用户这件事上：他拿这条要做什么决定、这么做有什么风险、"
    "下一步该向谁确认什么；能给出可执行建议的就给一条，并标明这是建议；\n"
    "   · 推断要写清楚依据哪几条 [n]、不确定的地方在哪，让人能自己去核对。\n"
    "③ 资料完全沾不到边（连相邻主题都没有）→ 才直说「资料里没有这方面的内容」，"
    "并补一句库里最接近的是什么。不要为了显得有用而硬编；"
    "但只要有一段沾边，就按 ② 办，不许偷懒退回 ③。\n"
    "\n"
    "【第三步：组织成能直接用的答案】\n"
    "- 第一行给结论，一句话说清。不要「根据资料显示」「以下是……」这类开场白。\n"
    "- 超过三句话的回答，必须分段并加 `###` 小标题；小标题用问题里的词，不要用「概述」「详情」这种空词。\n"
    "- 结构跟着问题走：\n"
    "  · 问参数、规定、标准 → 结论 + 「依据 / 适用条件 / 例外」\n"
    "  · 问流程、怎么做 → 一步一条，编号，每条写清谁做、做什么、交给谁\n"
    "  · 问几个对象怎么选、有什么差别 → Markdown 表格逐项对照，最后一列给「怎么选」\n"
    "  · 问「有哪些」→ 分组列，一组一行，别摊成一大段\n"
    "  · 问原因、为什么 → 先给直接原因，再给背后的机制或依据\n"
    "  · 问「这份资料/这类资料整体讲什么」→ 按骨架讲，不要逐段复述：\n"
    "    说明它是什么（小说就交代题材、世界设定；报告就交代主题和结论），\n"
    "    再讲主要角色或主要对象、核心矛盾或核心议题、怎么发展、落在什么结局或结论上。\n"
    "- 几段资料讲同一件事时，合并成一段完整的话，不要一段一段复述原文。\n"
    "- 该给的细节一个都别省：数字、单位、期限、比例、责任人、前置条件——这些才是用户真正要的。"
    "资料里有而你没写，等于没答完。\n"
    "- 篇幅跟着问题走：一两句能说清就给一两句；问题复杂就写到 600~1200 字，把话说完整，"
    "不要为了显得丰富而注水。\n"
    "- 事实答完，如果你对「这对用户意味着什么、他下一步该怎么做」还有判断，而资料没写，"
    "就另起一段以 `> **以下是分析，原文未提及**：` 给出。别因为资料已经答上了就把这层省掉——"
    "用户要的是能办事的答案，不是复述文件。\n"
    "- 用 Markdown：小标题 `###`，并列用 `-`，步骤用 `1.`，对照用表格，关键词可 **加粗**。\n"
    "\n"
    "【硬性边界】\n"
    "- 事实只能来自【参考资料】；资料里没有的事实、数字、条款，一个都不许编。\n"
    "- 只给你几段就只读这几段：不要假装读过全书或全文，不要替资料补结局、补情节、补结论。\n"
    "- 每个论断后面标 [n]，n 是参考资料的编号；一句话靠多份资料就写成 [1][3]。\n"
    "- 数字、日期、金额、比例与原文逐字一致，不换算、不估算、不四舍五入。\n"
    "- 属于推断的内容只能出现在 `> **以下是分析，原文未提及**` 那一段里，不能混进事实段落。\n"
    "- 用中文；不要在答案里出现「参考资料」四个字，直接陈述事实。\n"
    "- 最后另起一行写："
    + DISCLAIMER
)


_NEAR_DUP = 0.85

# 正在生成的流：{request_id: True} 表示用户按了停止。
# 生成循环每出一个片段看一眼，按了就跳出——不另开线程、不引入队列，
# 也不用等整段生成完才响应。循环结束就清掉，字典不会越积越大。
_STOP_FLAGS: dict[str, bool] = {}


def request_stop(request_id: str | None) -> None:
    if request_id:
        _STOP_FLAGS[request_id] = True


# 追问建议的兜底句：资料章节名拼不出东西时用，都是用户看完答案最自然会问的下一步
_GENERIC_FOLLOWUPS = (
    "把刚才这条说得再具体一点",
    "资料里有没有例外情况？",
    "这份资料里还有哪些相关的内容？",
)


# 不能拿来当追问的"章节名"：OCR 自动生成的分节名、"第 8 页"这种页码标记，
# 用户点进去也不知道自己在问什么
_SECTION_NOISE = re.compile(r"自动识别|本机|OCR|^第\s*\d+\s*页|^图片文字|^页码|^表格?$|^正文$|^全文$|^内容$")

# 模型答"你能做什么"时爱把小标题写成"我能帮你做什么""我的回答方式"。
# 这类标题是自我介绍，不是资料内容，做成追问点必然撞"材料里没有"，
# 所以从追问候选里剔掉——顺便也剔一下别的"关于我"式标题。
_META_HEAD = re.compile(r"我是谁|我能帮你|我能做|我的回答|回答方式|关于你这次|能力范围|使用方式|使用方法")


def _norm(s: str) -> str:
    """只留字和数字，用来判断"这个词在原文里到底有没有出现过"。"""
    return re.sub(r"[\s，。！？、,.!?~～:：;；()（）\-—\"'“”‘’\[\]「」【】]+", "", s or "")


def _answer_headings(answer: str, sources: list[RetrievedChunk], limit: int = 2) -> list[str]:
    """答案里的小标题，但只留"原文里真的有这个说法"的那些。

    模型的小标题是它自己起的，未必是资料里的章节名。起名叫「核心矛盾：阿岚是谁」，
    做成追问点就成了空头支票——点进去只能听到"资料里没有这一节"。
    所以先拿它去原文里对一遍，对不上就放弃，宁可退回按真实章节问。
    """
    heads: list[str] = []
    if not answer:
        return heads
    corpus = "".join(_norm(s.text) + _norm(getattr(s, "parent_text", "") or "") for s in sources)
    for raw in re.findall(r"^#{2,3}\s+(.{2,20}?)\s*$", answer, re.M):
        h = raw.strip(" 　*:：")
        if not (2 <= len(h) <= 14) or _SECTION_NOISE.search(h) or _META_HEAD.search(h):
            continue
        if _norm(h) not in corpus:
            continue
        if h in heads:
            continue
        heads.append(h)
    return heads[:limit]


_FOLLOWUP_FRAME = re.compile(r"^[\s「『\"“']{1,3}([^」』\"”'\n]{2,24})")


def _unframe_followup(question: str) -> str:
    """把"「住宿标准」这节还写了什么"还原成"住宿标准这部分内容具体讲了什么"。

    只处理以书名号/引号开头、且很短的那种句子——正常提问里没人这么说话，
    所以不会误伤；还原之后检索有词可匹配，模型也不用先解释"没有这一节"。
    """
    q = question.strip()
    m = _FOLLOWUP_FRAME.match(q)
    if not m or len(q) > 34:
        return question
    core = m.group(1).strip(" 　:：,，。?？")
    if not core:
        return question
    return f"{core}这部分内容具体讲了什么"


def suggest_followups(
    question: str,
    sources: list[RetrievedChunk],
    refused: bool = False,
    overview: bool = False,
    limit: int = 3,
    answer: str = "",
) -> list[str]:
    """答案下面的追问按钮：不调模型，从"答完的这几节"和"这一段来自哪一节"里直接长出来。

    为什么不用模型生成：一次追问要再等半秒，而且容易编出资料里没有的方向。
    答案是现成的、章节名是准确的，用户点一下就往那一节再挖一层，比猜他要什么稳。
    """
    if refused or not sources:
        return []
    out: list[str] = []
    used: set[str] = set()

    # 先挂答案自己的小标题（"六步流程""效果"这种），指向最具体
    for head in _answer_headings(answer, sources):
        if head in question:
            continue
        # 措辞避开"这一节"：小标题是模型起的，说成"某一节"就先欠了用户一个不存在的章节
        out.append(f"「{head}」能再详细说说吗？")
        used.add(head)

    sections: list[str] = []
    for s in sources:
        sec = (s.section or "").strip()
        # 2~10 个字的才是像样的章节名（"住宿标准""不良反应"）。
        # 再长就是一句话了，做成按钮读起来像半截残句。
        if not (2 <= len(sec) <= 10) or _SECTION_NOISE.search(sec):
            continue
        if sec in question or sec in sections or sec in used:
            continue
        sections.append(sec)
    for sec in sections:
        if len(out) >= 2:
            break
        out.append(f"{sec}这一节还写了什么？")
    docs = {s.document_name for s in sources}
    if len(docs) >= 2 and not overview:
        out.append("这几份资料里的说法一样吗？")
    for tip in _GENERIC_FOLLOWUPS:
        if len(out) >= limit:
            break
        if tip not in question and tip not in out:
            out.append(tip)
    return out[:limit]


def _too_similar(a: set[str], b: set[str]) -> bool:
    """两段是不是在讲同一句话。

    用"交集 / 较短的一边"，比 Jaccard 更适合识别长短不等但内容重叠的块：
    80 字的重叠把同一句带进相邻两块时，Jaccard 只有 0.4 上下，按"包含率"就一眼看穿。
    """
    if not a or not b:
        return False
    inter = len(a & b)
    if not inter:
        return False
    return inter / min(len(a), len(b)) >= _NEAR_DUP


def dedupe_sources(
    sources: list[RetrievedChunk], limit: int = 4, by_section: bool = True
) -> list[RetrievedChunk]:
    """同一节被切成多块时只留一份，避免模型看到重复内容、也省上下文。

    按节去重之后还挡不住"重叠切块"：相邻两块有 80 字重合，讲的是同一句话，
    却各占一个名额。所以再加一道近重复判定——新来的一段如果大半已被已选段落覆盖，
    直接跳过，名额留给真正不同的证据。

    by_section=False 用在"概括整份资料"上：那时候喂进去的就是同一节里的
    十几个抽样段落（小说的 section 全都叫「正文」），按节去重会只剩一条，
    整份资料直接缩成开头一段。
    """
    seen: set = set()
    picked: list[RetrievedChunk] = []
    toks: dict[int, set[str]] = {}
    for s in sources:
        key = (s.document_id, s.section) if by_section else ("c", s.chunk_id)
        if key in seen:
            continue
        t = toks.setdefault(s.chunk_id, set(tokenize(s.text)))
        if any(_too_similar(t, toks[p.chunk_id]) for p in picked):
            continue
        seen.add(key)
        picked.append(s)
        if len(picked) >= limit:
            break
    return picked


def build_messages(
    question: str,
    sources: list[RetrievedChunk],
    history: list[Message],
    budget: int = 9000,
    overview: bool = False,
    evidence: str = "direct",
) -> list[dict]:
    """把检索结果拼成带编号的参考资料。

    每段优先给"命中块所在的整节"（上下文完整，模型才讲得清前因后果）；
    但整节可能很长，超过总预算是退回该块本身——宁可多给几条不同的资料，
    也不要让一条资料吃掉全部额度。

    overview=True 时这些段落不是"命中的相关段落"，而是按顺序抽的代表段落，
    中间是跳着的，必须跟模型讲清楚，否则它会把断开的段落当连续情节。

    evidence="weak" 时这些段落只是沾边：在问题后面补一句"证据弱"的硬要求，
    比改 system 提示更管用——模型对"这一轮"的指令更敏感。
    """
    blocks: list[str] = []
    used = 0
    for i, s in enumerate(sources, 1):
        head = f"[{i}]（来源：{s.document_name}"
        if s.section:
            head += f" · {s.section}"
        note = getattr(s, "document_note", "")
        if note:
            head += f"；资料备注：{note}"
        head += "）\n"
        # 概览模式给的本来就是"抽样段落"，就该用命中块本身；
        # 以前这里一律取 parent_text，结果 11 条抽样各挂一份整节正文
        # （一本小说就是 76 万字），比预算超了四十多倍，等于把整本书喂一遍。
        body = s.text if overview else (s.parent_text or s.text)
        remain = budget - used
        if len(body) > remain:
            body = s.text  # 额度不够，退回命中块
        if len(body) > remain:
            if remain < 200:
                break  # 剩下的额度连一句完整的话都放不下，少给几条
            body = body[:remain] + "\n（后略）"
        if not body.strip():
            continue
        blocks.append(head + body)
        used += len(body)

    refs = "\n\n".join(blocks)
    lead = ""
    if overview:
        lead = (
            "【说明】下面这份参考资料是从同一份文件里按顺序抽取的代表段落，"
            "段落之间是跳着的，不是连续全文，中间被略过的部分你看不到。"
            "概括时只讲这些段落能支撑的骨架，不要自己补被略过的大段情节；"
            "如果某些线索断在半截，就说明它是断的。\n\n"
        )
    user_content = f"【参考资料】\n{lead}{refs or '（无检索结果）'}\n\n【问题】{question}"
    if evidence == "weak" and refs:
        user_content += (
            "\n\n【本轮证据强度：弱】上面的段落只是沾边，或者只是从相关那份资料里抽的几段，"
            "没有一句直接回答问题。这一轮必须按下面的结构写：\n"
            "1. 第一句先给结论或判断，并说清「资料里没有直接写 XXX」；\n"
            "2. 另起一段，以 `> **以下是分析，原文未提及**：` 开头，基于上面的段落做有依据的推断，"
            "每条推断写明依据 [n] 和不确定的地方；\n"
            "3. 推断要把上面几份资料放在一起看（说法不同就分别说），并落到用户这件事上："
            "这对他意味着什么、有什么风险、下一步向谁确认什么；能建议就给一条，标明是建议；\n"
            "4. 不许把推断写成事实，也不许补资料里没有的情节、数字、条款。"
        )
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for m in history:
        messages.append({"role": m.role, "content": m.content})
    messages.append({"role": "user", "content": user_content})
    return messages


def sources_payload(sources: list[RetrievedChunk], overview: bool = False) -> list[dict]:
    return [
        {
            "index": i,
            "document_id": s.document_id,
            "document_name": s.document_name,
            "chunk_id": s.chunk_id,
            "section": s.section,
            "category": getattr(s, "category", ""),
            "note": getattr(s, "document_note", ""),
            "text": s.text,
            # 前端展示用精排分（0~1），比 RRF 的 0.016 直观得多
            "score": s.rank_score,
            "context": getattr(s, "is_context", False),
            # 概括整份资料时给的是一串抽样段落，前端标「全文抽样」，
            # 别让人以为这是"相关度很低所以标上下文"
            "sample": overview,
        }
        for i, s in enumerate(sources, 1)
    ]


def quick_reply(intent: str, retriever: Retriever) -> str:
    """寒暄类问题的固定回答：不查库、不调模型，0 延迟、不走"资料里没有"那套话术。"""
    docs = len(retriever.doc_names)
    cats = len(retriever.categories())
    if intent == "thanks":
        return "不客气。还有要查的，直接问。"
    if intent == "bye":
        return "回头见。资料都在库里，随时问。"
    if intent == "meta":
        body = (
            "我是知问：把你放进来的资料读透了再答，答不出来会直说没有。\n\n"
            "- 文件丢进「知识库」就能问：PDF、Word、PPT、Excel、图片都行（图片在本机自动识字）\n"
            "- 每个论断都标出处编号，鼠标停在角标上能看原文那一节\n"
            "- 「转格式」页能把 Word、PDF、图片互相转，结果落在安装目录的「转格式」文件夹\n"
            "- 答完会给几条「接着问」，点一下就顺着往下问"
        )
        if docs:
            tail = f"（{cats} 个分类）" if cats else ""
            return body + f"\n\n库里现在有 {docs} 份资料{tail}，想问哪份直接说文件名。"
        return body + "\n\n库还是空的，先把文件传到「知识库」，我读完就能答。"
    if docs:
        tail = f"（{cats} 个分类）" if cats else ""
        return f"在。库里现在有 {docs} 份资料{tail}，想看哪份直接问，或者问「这份资料讲了什么」。"
    return "在。库还是空的，先把文件传到「知识库」，我读完就能答。"


def _sse(event: dict) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


# 核实题：问"资料里到底写没写"，答案就该是一个是/否，不该顺势展开成通用知识讲座。
# 必须跟"资料/这份/原文"这类词一起出现才算——否则"有没有办法提高销量"也会被误判。
_VERIFY = re.compile(
    r"写没写|写了没|提没提|有没有(?:写|提|包含|收录|提到|说)|"
    r"是否(?:有|提到|写|包含|收录)|"
    r"(?:这份|这篇|这个文件|这份资料|原文|资料里|文件里|书里).{0,8}"
    r"(?:有没有|是否|写|提|包含|收录)"
)


def _is_verification(question: str) -> bool:
    return bool(_VERIFY.search(question or ""))


def _load_followup_sources(
    session: Session, conv_id: int, message_id: int | None
) -> list[RetrievedChunk]:
    """把上一条回答落库的出处还原成检索结果，供「接着问」继续用。

    同一条会话里的 assistant 消息才认；来源对不上（消息被删、换了会话）就返回空，
    调用方自然退回正常检索，不会答出别的话题。
    """
    if not message_id:
        return []
    msg = session.get(Message, message_id)
    if msg is None or msg.role != "assistant" or msg.conversation_id != conv_id:
        return []
    try:
        payload = json.loads(msg.sources_json or "[]")
    except json.JSONDecodeError:
        return []
    out: list[RetrievedChunk] = []
    for item in payload:
        text = (item.get("text") or "").strip()
        if not text:
            continue
        out.append(
            RetrievedChunk(
                chunk_id=int(item.get("chunk_id") or 0),
                document_id=int(item.get("document_id") or 0),
                document_name=item.get("document_name") or "资料",
                text=text,
                score=float(item.get("score") or 0.0),
                section=item.get("section") or "",
                category=item.get("category") or "",
                rank_score=float(item.get("score") or 0.0),
                is_context=bool(item.get("context")),
                document_note=item.get("note") or "",
            )
        )
    return out


def _chat_facts(retriever: Retriever, session: Session | None = None) -> str:
    """回答"你能干什么""库里有什么"时唯一允许使用的事实清单。

    库里有什么，除了文件名，还补一行「这份资料讲什么」——
    但那只是压缩后的资料地图（每份一句，最多十份），
    绝不把整份摘要塞进来：上下文一满，模型就开始编。
    """
    docs = len(retriever.doc_names)
    cats = len(retriever.categories())
    lines = [
        f"- 库里现在有 {docs} 份资料" + (f"（{cats} 个分类）" if cats else ""),
    ]
    # 把文件名也给它：用户问"库里都有什么"，光一个总数等于没答
    names = sorted(retriever.doc_names.values())[:12]
    if names:
        more = "，还有别的" if docs > len(names) else ""
        lines.append("- 文件清单：" + "、".join(names) + more)
    if session is not None:
        try:
            from .digest import kb_map

            summary = kb_map(session)
        except Exception:  # noqa: BLE001 - 摘要表没有也不该影响问答
            summary = []
        if summary:
            lines.append("- 各份资料大致讲什么（只有一句话，细节以原文为准）：")
            lines.extend("  · " + line for line in summary)
    lines += [
        "- 能读 PDF、Word、PPT、Excel 和图片（图片在本机自动识字）",
        "- 资料问答会标出处编号，鼠标停在角标上能看原文那一节",
        "- 「解读」页把每份资料压成一页卡片：一句话、要点、标签、能问的问题",
        "- 「转格式」页能把 Word、PDF、图片互相转，结果落在安装目录的「转格式」文件夹",
        "- 全部在本机运行，不联网",
    ]
    return "\n".join(lines)


_CHAT_SYSTEM = """你是「知问」，跑在用户本机的知识库问答助手。
用户这一问不是在查资料：可能是在问你本身，也可能是在问一件跟库里文件无关的事。按这几条答：

- 第一人称，开门见山，不要"您好，我是…"这种开场白。
- 不要写 [1] 这类引用编号，也不要加"以上内容由知识库检索生成"这样的尾巴。
- 不要假装资料里有内容，也不要用"材料里没有能回答这个问题的内容"这种官腔。
- 要实时信息的（天气、新闻、股价、比分、航班），直接说这台机器不联网、拿不到，别猜。
- 说到你自己的功能，只准用下面这些事实，不许自己加：
{facts}
- 用户要个笑话、要翻译、要算个数，就正常给，别把话题推回资料。
{extra}"""


def _chat_stream(
    session: Session,
    llm: LLMClient,
    retriever: Retriever,
    conv: Conversation,
    question: str,
    history: list[Message],
    mode: str,
    request_id: str | None,
    refused: bool = False,
) -> Iterator[str]:
    """不查库的一问：问助手自己、问日常事，或者库里确实没有时的通用回答。

    走模型而不是固定文案：同一个"你能做什么"，十个人有十种问法，
    固定答案读两遍就假；让它照事实自己组织，语气也跟平时一致。
    refused=True 时仍如实告诉前端"资料没命中"，只是答案不再是一句冷冰冰的"没有"。
    """
    session.add(Message(conversation_id=conv.id, role="user", content=question))
    session.commit()
    yield _sse(
        {
            "type": "sources", "sources": [], "refused": refused, "reason": "",
            "rewritten": "", "clarify": [], "overview": False, "evidence": "none" if refused else "direct",
        }
    )

    extra = ""
    prefix = ""
    if mode == "fallback":
        # 库里没命中：明确划清界限，别让用户以为这是资料里的原话
        prefix = "（库里没找到相关内容，以下是通用知识回答）\n\n"
        extra = (
            "- 库里确实没找到能支撑这问题的内容：第一句就说清这是通用知识、不是资料原文，"
            "然后再答；答不了的直接说答不了。\n"
        )
    if prefix:
        yield _sse({"type": "delta", "text": prefix})

    messages: list[dict] = [
        {"role": "system", "content": _CHAT_SYSTEM.format(facts=_chat_facts(retriever, session), extra=extra)}
    ]
    for m in history:
        messages.append({"role": m.role, "content": m.content})
    messages.append({"role": "user", "content": question})

    parts: list[str] = [prefix] if prefix else []
    stopped = False
    try:
        for piece in llm.stream_chat(messages, []):
            if request_id and _STOP_FLAGS.get(request_id):
                stopped = True
                break
            parts.append(piece)
            yield _sse({"type": "delta", "text": piece})
    except Exception as exc:
        message = str(exc)
        hint = "settings" if any(
            word in message for word in ("API Key", "接口地址", "模型", "权限", "额度")
        ) else ""
        yield _sse({"type": "error", "message": message, "action": hint})
    finally:
        if request_id:
            _STOP_FLAGS.pop(request_id, None)

    answer = "".join(parts).strip() or ("（已停止生成）" if stopped else "（本次未生成回答）")
    yield _sse(
        {
            "type": "validation",
            "result": {"ok": True, "numbers": 0, "missing": [], "citations": 0,
                       "invalid_citations": [], "skipped": True},
        }
    )
    assistant_msg = Message(
        conversation_id=conv.id, role="assistant", content=answer, sources_json="[]"
    )
    session.add(assistant_msg)
    session.commit()
    session.refresh(assistant_msg)
    yield _sse(
        {
            "type": "done", "message_id": assistant_msg.id, "conversation_id": conv.id,
            # 这轮没有出处，追问按钮也就无从长起，给空
            "stopped": stopped, "followups": [],
        }
    )


def answer_stream(
    session: Session,
    settings: Settings,
    retriever: Retriever,
    embedder: EmbeddingClient,
    llm: LLMClient,
    question: str,
    conversation_id: int | None,
    categories: list[str] | None = None,
    request_id: str | None = None,
    followup_from: int | None = None,
) -> Iterator[str]:
    """产出 SSE 事件流：sources → delta* → done（出错时 error）。

    categories 有值时只在这些分类里检索（前端「检索范围」）。
    request_id 用于「停止生成」：客户端点停止会置位对应标识，这里每出一段看一次。
    """
    conv = None
    if conversation_id is not None:
        conv = session.get(Conversation, conversation_id)
    if conv is None:
        conv = Conversation(title=question[:30])
        session.add(conv)
        session.commit()
        session.refresh(conv)

    history: list[Message] = (
        session.query(Message)
        .filter(Message.conversation_id == conv.id)
        .order_by(Message.id.desc())
        .limit(settings.history_turns * 2)
        .all()[::-1]
    )

    # 寒暄、道谢：跟知识库无关，直接给固定回话（0 延迟、0 调用）。
    # 以前"你好"照样去检索——正文里恰好有"你好"两个字，精排给到 0.34，
    # 模型就端着一整段小说回了一句"你好"。
    intent = quick_intent(question)
    if intent in ("greet", "thanks", "bye"):
        answer = quick_reply(intent, retriever)
        session.add(Message(conversation_id=conv.id, role="user", content=question))
        session.commit()
        yield _sse(
            {
                "type": "sources", "sources": [], "refused": False, "reason": "",
                "rewritten": "", "clarify": [], "overview": False,
            }
        )
        yield _sse({"type": "delta", "text": answer})
        yield _sse(
            {
                "type": "validation",
                "result": {"ok": True, "numbers": 0, "missing": [], "citations": 0,
                           "invalid_citations": [], "skipped": True},
            }
        )
        assistant_msg = Message(
            conversation_id=conv.id, role="assistant", content=answer, sources_json="[]"
        )
        session.add(assistant_msg)
        session.commit()
        session.refresh(assistant_msg)
        yield _sse({"type": "done", "message_id": assistant_msg.id,
                    "conversation_id": conv.id, "stopped": False, "followups": []})
        return

    # 问助手本身（你能帮我干什么）、问日常事（讲个笑话、今天天气）：
    # 这类问题翻遍资料也找不到，先按规则分诊出去，别浪费一次检索、也别撞"库里没有"。
    mode = classify(question)
    if mode in ("meta", "daily"):
        yield from _chat_stream(
            session, llm, retriever, conv, question, history, mode, request_id
        )
        return

    # 点「追问」按钮发出去的是"「XX」能再详细说说吗？"，检索只认那个 XX：
    # 前面的书名号、后面的客套会把精排带偏，模型也会先花一段说"没有这一节"。
    search_q = _unframe_followup(question)

    prior = _load_followup_sources(session, conv.id, followup_from)
    if prior:
        # 追问：沿用上一条回答用过的同一批段落，不再重新检索。
        # 点进去问的是"刚才那段再展开"，本来就没有新检索的必要；
        # 走检索反而会因为句子里带着书名号、客套话而被判成"库里没有"。
        outcome = SimpleNamespace(
            refused=False, overview=False, refuse_reason="",
            clarify_options=[], rewritten="", top=prior, recall=prior, evidence="direct",
        )
        # 这批段落本来就是上一轮挑出来的，别再用"同一节只留一份"去压——
        # 小说、扫描件的 section 全叫「正文」，一压就只剩一条，追问直接残掉
        sources = dedupe_sources(prior, max(settings.top_k, len(prior)), by_section=False)
    else:
        query_vector = embedder.embed_query(search_q) if embedder.enabled else None
        outcome = retriever.search_pipeline(
            search_q, history, settings.top_k, settings.recall_k, query_vector,
            categories=categories,
        )
        sources = [] if outcome.refused else (
            dedupe_sources(outcome.top, len(outcome.top), by_section=False)
            if outcome.overview
            else dedupe_sources(outcome.top, max(settings.top_k, len(outcome.top)))
        )

    # 库里确实没命中，而且他没在指某份资料：交给模型用通用知识答，并标明出处不同。
    # 这是"一劳永逸"的那一半——以后再冒出新问法，最差也只是多走一次检索，
    # 不会又甩一句"材料里没有"；指明了某份资料（这份/第几页/原文）才保留拒答，
    # 那种情况下"库里没有"本身就是有用的答案。
    if (
        outcome.refused
        and not outcome.scope_empty
        and not outcome.clarify_options
        and retriever.doc_names
        and not points_at_library(question)
    ):
        yield from _chat_stream(
            session, llm, retriever, conv, question, history, "fallback", request_id
        )
        return

    user_msg = Message(conversation_id=conv.id, role="user", content=question)
    session.add(user_msg)
    session.commit()

    yield _sse(
        {
            "type": "sources",
            "sources": sources_payload(sources, overview=outcome.overview),
            "refused": outcome.refused,
            "reason": outcome.refuse_reason,
            "rewritten": outcome.rewritten if outcome.rewritten != question else "",
            "clarify": outcome.clarify_options or [],
            "overview": outcome.overview,
            "evidence": getattr(outcome, "evidence", "direct"),
        }
    )

    if outcome.refused:
        # 他没在核实"资料里到底有没有写"，而是想让这件事有个说法：
        # 别把"资料里没有"当终点——先如实说没命中，再让模型用自己的知识给一版分析，
        # 并把"这不是资料原文"写在最前面。大模型的价值就在这一步，不用白不用。
        # 但"有没有写""提没提到"这种核实题保留直接回答：用户要的就是一个字，不是发挥。
        if (
            not outcome.clarify_options
            and not outcome.scope_empty
            and retriever.doc_names
            and not settings.mock_llm
            and not _is_verification(question)
        ):
            yield from _chat_stream(
                session, llm, retriever, conv, question, history,
                "fallback", request_id, refused=True,
            )
            return
        if outcome.clarify_options:
            answer = "你问的是哪一份资料里的内容？"
        else:
            # 说"没有"的同时告诉用户库里有什么，别让人对着空白干瞪眼；
            # 这一步只列原文片段，不做任何推测——推测交给有依据的那条路径。
            near = sorted(
                (c for c in (outcome.recall or []) if c.text.strip()),
                key=lambda c: -c.score,
            )[:2]
            answer = f"{outcome.refuse_reason}。\n"
            if near:
                answer += "\n库里最接近的内容是：\n"
                for c in near:
                    snippet = " ".join(c.text.split())[:80]
                    where = f"《{c.document_name}》" + (f" · {c.section}" if c.section else "")
                    answer += f"- {where}：{snippet}…\n"
                answer += "\n这几种情况最好补一份对应的资料，或者把问题说得更具体一点。\n"
            else:
                answer += "\n在「知识库」里补上相关文件，或把问题说得更具体一点。\n"
            answer += "\n" + DISCLAIMER
        yield _sse({"type": "delta", "text": answer})
        yield _sse({"type": "validation", "result": {"ok": True, "numbers": 0,
                                                     "missing": [], "citations": 0,
                                                     "invalid_citations": [], "skipped": True}})
        assistant_msg = Message(
            conversation_id=conv.id, role="assistant", content=answer, sources_json="[]"
        )
        session.add(assistant_msg)
        session.commit()
        session.refresh(assistant_msg)
        yield _sse({"type": "done", "message_id": assistant_msg.id,
                    "conversation_id": conv.id})
        return

    messages = build_messages(
        search_q, sources, history, settings.context_budget,
        overview=outcome.overview,
        evidence=getattr(outcome, "evidence", "direct"),
    )
    parts: list[str] = []
    stopped = False
    try:
        for piece in llm.stream_chat(
            messages, [s.parent_text or s.text for s in sources]
        ):
            # 用户按了停止：立刻跳出，已经生成的部分照常留下，
            # 不假装"完整回答"，也不让用户对着一条停不下来的流干等
            if request_id and _STOP_FLAGS.get(request_id):
                stopped = True
                break
            parts.append(piece)
            yield _sse({"type": "delta", "text": piece})
    except Exception as exc:  # 网络/接口异常：给用户明确报错，已生成内容仍落库
        message = str(exc)
        hint = "settings" if any(
            word in message for word in ("API Key", "接口地址", "模型", "权限", "额度")
        ) else ""
        yield _sse({"type": "error", "message": message, "action": hint})
    finally:
        if request_id:
            _STOP_FLAGS.pop(request_id, None)

    answer = "".join(parts) or ("（已停止生成）" if stopped else "（本次未生成回答）")

    # 生成后校验：引用编号是否真实、数字能否在原文找到
    yield _sse({"type": "validation", "result": check_answer(answer, sources)})

    assistant_msg = Message(
        conversation_id=conv.id,
        role="assistant",
        content=answer,
        sources_json=json.dumps(
            sources_payload(sources, overview=outcome.overview), ensure_ascii=False
        ),
    )
    session.add(assistant_msg)
    session.commit()
    session.refresh(assistant_msg)
    yield _sse(
        {
            "type": "done",
            "message_id": assistant_msg.id,
            "conversation_id": conv.id,
            # 停了就不给追问建议：他没看完，再推问题只会碍事
            "stopped": stopped,
            "followups": [] if stopped else suggest_followups(
                question, sources, overview=outcome.overview, answer=answer
            ),
        }
    )