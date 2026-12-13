"""查询理解：把口语化的追问改写成独立问题，并识别问题涉及的主题。

两件事：
1. rewrite —— 「那期限呢？」这类省略主语的追问，结合历史补成
   「年假审批的期限是多久？」。默认走规则（零延迟、可解释），
   配置了大模型时可切成模型改写。
2. detect_topics —— 识别查询里提到的「主题」（一般是知识库里某份资料的
   名字，如「员工手册」「A 产品参数」），用于把检索范围限定在这份资料内。
   别名表里内置了一些常见资料的简称（如「产品A」），只有在库里确实有这份资料时才生效，
   通用领域完全不受影响。

为什么必须做主题过滤：每份资料的分块前缀都带自己的名字，同一个名字在它
自己的七八个块里反复出现，BM25 会把它当"常见词"降权；而"标准""流程"
这类词在许多资料里都有。结果是问 A 文件时，B 文件里恰好含"流程"的块排到
前面。限定文档范围是治本的办法。
"""
from __future__ import annotations

import re

# 别名 → 正式名。库里的 product 字段是资料主题，所以别名要先归一。
# 这张表只影响"库里真有同名资料"的情况；库外的别名不会命中，问别家的东西
# 也不会被错认成库里的资料。换成自己的资料时，把这里的条目一并改掉即可。
TOPIC_ALIASES: dict[str, str] = {
    "员工手册": "员工手册",
    "差旅报销标准": "差旅报销标准",
    "报销标准": "差旅报销标准",
    "差旅标准": "差旅报销标准",
    "产品A技术参数": "产品A技术参数",
    "产品A": "产品A技术参数",
    "A产品": "产品A技术参数",
    "产品B技术参数": "产品B技术参数",
    "产品B": "产品B技术参数",
    "B产品": "产品B技术参数",
    "项目验收规范": "项目验收规范",
    "验收规范": "项目验收规范",
}
# 兼容旧名（测试与外部脚本可能还在引用）
DRUG_ALIASES = TOPIC_ALIASES

# 追问开场词：出现在句首且没带主题名，说明这句话在指代上文
_PRONOUN_HEAD = re.compile(r"^(那|它|这个|该药|其|此|这药|这种药|上述)")
# 句中出现也算"在说上文"，但只用于"补主语"这种安全动作
_PRONOUN_ANY = re.compile(r"(那|它|这个|该|其|此|这药|这种药|上述)")
# 没有指代词、但很短，大概率也在追问上文（"有禁忌吗"）
_SHORT_FOR_HISTORY = 10
# 反过来，触发"反问"要更严：句首指代，或者短到几乎没有信息量
_SHORT_FOR_CLARIFY = 6


def is_context_dependent(question: str) -> bool:
    """这句话是不是在指代上文而自己没说清主语（用来决定要不要反问）。

    判据要严：句首出现指代词，或者整句短到装不下实体。
    「治急性鼻窦炎的那个中成药怎么冲服」虽然含"那个"，但它自己有主语，
    不能被判成追问。
    """
    q = question.strip()
    return bool(_PRONOUN_HEAD.match(q)) or len(q) <= _SHORT_FOR_CLARIFY


def needs_history(question: str) -> bool:
    """要不要去上文找主语。比反问宽松：补主语没有副作用。"""
    q = question.strip()
    return bool(_PRONOUN_ANY.search(q)) or len(q) <= _SHORT_FOR_HISTORY


# 固定栏目。这些栏目在文本里找不到，就是这份资料真的没写，
# 不该拿相邻段落凑一个答案。只收"有就是有、没有就是没有"的结构性字段，
# 像"年龄""中成药"这种能用别的话表达的，不能放进来，否则会误判。
_STRUCTURAL_FIELDS: dict[str, tuple[str, ...]] = {
    "英文名": ("英文", "English"),
    "英文名称": ("英文", "English"),
    "版本": ("版本", "version", "V"),
    "有效期": ("有效期", "有效期限"),
    "价格": ("价格", "报价", "元"),
    "联系人": ("联系人", "负责人", "联系方式"),
}


def structural_gap(question: str, corpus: str) -> str | None:
    """问题问的是某个固定栏目，但资料里压根没有这个栏目。"""
    for field, needles in _STRUCTURAL_FIELDS.items():
        if field in question and not any(n in corpus for n in needles):
            return field
    return None


def detect_topics(text: str, known_products: set[str]) -> set[str]:
    """返回查询中提到、且库里确实有的主题名。

    两步：先查别名表（"快力"→"莫沙必利"），再对库里的主题名做直接包含匹配
    （"员工手册里怎么请假" → 命中「员工手册」）。不收单字主题，避免"表"
    "单"这类字出现在任何句子里都算命中。
    """
    hits: set[str] = set()
    for alias, canonical in TOPIC_ALIASES.items():
        if alias in text and canonical in known_products:
            hits.add(canonical)
    for product in known_products:  # 新上传的资料没登记别名时，直接按名字匹配
        if len(product) >= 2 and product in text:
            hits.add(product)
    return hits


# 兼容旧名
detect_drugs = detect_topics


# ---------------------------------------------------------------- 检索侧用的词表
# 口语 → 书面语。以前这张表只给精排用，可召回阶段根本捞不到含「嗜睡」的段落，
# 精排再准也拿不到它——这是"口语提问搜不到"的真正原因，不是排序不准。
SYNONYMS: dict[str, tuple[str, ...]] = {
    "犯困": ("嗜睡",), "困": ("嗜睡",), "想睡": ("嗜睡",),
    "拉肚子": ("腹泻", "稀便"), "胃疼": ("腹痛", "胃痛"),
    "心慌": ("心悸", "心动过速"), "心跳快": ("心悸", "心动过速"),
    "副作用": ("不良反应",), "口干": ("口渴", "口干"),
    "忌口": ("禁忌",), "不能吃": ("禁用", "禁忌"),
    "能吃吗": ("禁用", "慎用"), "过敏": ("过敏",),
}

# 疑问词/虚词。算关键词覆盖率时排除，否则"多少""怎么"这种哪都有的词会稀释信号；
# 二次检索时也要剥掉它们，只留实词。
STOPWORDS = {
    "的", "了", "吗", "呢", "是", "有", "和", "与", "或", "在", "会", "能", "要",
    "什么", "怎么", "怎样", "如何", "为什么", "多少", "哪些", "哪个", "哪一个",
    "那个", "这个", "请问", "一下", "可以", "需要", "应该", "是不是", "有没有",
    "还有", "以及", "的话", "一般", "通常", "都", "也", "就", "还",
}


def expand_terms(question: str, tokens: list[str]) -> list[str]:
    """把问题里的口语词补成书面语，只增不改。

    只在查询侧做（资料正文按原词建索引），所以不会污染 BM25 的统计。
    """
    extra: list[str] = []
    for cue, targets in SYNONYMS.items():
        if cue in question:
            for t in targets:
                if t not in tokens and t not in extra:
                    extra.append(t)
    return tokens + extra


# ---------------------------------------------------------------- 意图：这句话要不要查库
# 寒暄、道谢、问"你能干什么"跟知识库没关系。以前照常检索，
# 「你好」两个字在正文里出现过，精排就能给到 0.34，模型于是拿一段小说回答了"你好"。
_GREETING = (
    "你好", "您好", "哈喽", "嗨", "hi", "hello", "在吗", "在么", "早上好",
    "上午好", "下午好", "晚上好", "晚安", "好的", "嗯", "哦",
)
_THANKS = ("谢谢", "谢了", "多谢", "感谢", "辛苦了", "thx", "thanks")
_BYE = ("再见", "拜拜", "bye", "回头见")
# 括号里那个"都/会"是给人留的：他问"你都能做什么"，字面跟"你能做什么"差一个"都"，
# 老写法认不出来，就端着一段小说去回答自我介绍。
# 但"你能做什么，顺便查下报销标准"这种半句混合的不能被吃掉——由 quick_intent 的字数兜底。
_META = re.compile(
    r"你是谁|你叫什么名字|你叫什么|你(?:都)?(?:能|会)(?:做|干)(?:什么|啥|点儿?什么)?|"
    r"你(?:都)?会(?:什么|啥|点儿?什么)?|能干什么|有什么功能|有什么能力|你能帮我(?:做)?什么|"
    r"怎么用你|怎么使用你|怎么用这个|使用说明|帮助文档|使用帮助"
)
_STRIP = re.compile(r"[\s，。！？、,.!?~～:：;；()（）\-—\"'“”‘’]+")


def quick_intent(question: str) -> str:
    """greet / thanks / bye / meta / ask。

    判据是"整句除了寒暄没别的了"：把命中的客套词全抠掉，剩下不到三个字才算。
    「你好，问下住宿标准」「怎么用莫沙必利」都不能被当成打招呼。
    """
    q = _STRIP.sub("", question).lower()
    if not q:
        return "greet"

    hits = _META.findall(q)
    if hits:
        rest = q
        for w in hits:
            rest = rest.replace(w, "")
        if len(rest) <= 2:
            return "meta"

    for intent, words in (("greet", _GREETING), ("thanks", _THANKS), ("bye", _BYE)):
        for w in words:
            rest = q.replace(w, "")
            if len(rest) != len(q) and len(rest) <= 2:
                return intent
    return "ask"


def rewrite(
    question: str, history: list[dict] | list, known_products: set[str]
) -> tuple[str, set[str]]:
    """返回 (改写后的问题, 命中的主题集合)。

    history 每项需有 .role / .content（ORM 对象或 dict 都兼容）。
    """
    q = question.strip()
    drugs = detect_topics(q, known_products)
    if drugs:
        return q, drugs

    needs_context = needs_history(q)
    if not needs_context:
        return q, drugs

    for msg in reversed(list(history)):
        role = msg.role if hasattr(msg, "role") else msg.get("role")
        content = msg.content if hasattr(msg, "content") else msg.get("content", "")
        if role != "user":
            continue
        prev = detect_topics(content, known_products)
        if prev:
            topic = sorted(prev)[0]
            return f"{topic}{q}", prev
    return q, drugs


def rewrite_with_llm(client, question: str, history: list) -> str | None:
    """可选：配置大模型后用模型改写。失败返回 None，调用方回退规则改写。"""
    if client is None or getattr(client, "settings", None) is None:
        return None
    if client.settings.mock_llm:
        return None
    recent = "\n".join(
        f"{m.role}: {m.content}" for m in list(history)[-4:]
    )
    prompt = (
        "把用户最后一句话改写成一个不依赖上下文、自带主语的独立问题。"
        "只输出问题本身，不要解释。\n\n"
        f"上文：\n{recent}\n\n最后一句：{question}\n独立问题："
    )
    try:
        return client.complete([{"role": "user", "content": prompt}]).strip()
    except Exception:
        return None