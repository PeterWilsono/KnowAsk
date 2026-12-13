"""生成结果校验：回答里的引用编号和数字，必须能在检索到的原文里找到。

为什么医药场景必须做：提示词写"只依据资料、标注 [n]"是软约束，模型照样会
标错编号、或者把 5mg 写成 10mg。这里做两道硬检查：

1. 引用真实性 —— [n] 的 n 必须真的存在于本次给出的资料编号里
2. 数字回查 —— 回答里出现的剂量/频次/百分比，必须能在引用原文中找到

校验不过不等于回答一定错，但必须让人看见，不能默默放过。
"""
from __future__ import annotations

import re

_NUM_UNIT = re.compile(
    r"(\d+(?:\.\d+)?)\s*(mg|毫克|g|克|ml|毫升|片|袋|粒|次|小时|分钟|天|日|周|公斤|kg|%)",
    re.IGNORECASE,
)
_CITE = re.compile(r"\[(\d+)\]")


def check_answer(answer: str, sources: list) -> dict:
    """返回 {ok, numbers, missing, citations, invalid_citations}。"""
    corpus = "\n".join(
        (getattr(s, "parent_text", "") or getattr(s, "text", "")) for s in sources
    )

    numbers = [f"{v}{u}" for v, u in _NUM_UNIT.findall(answer)]
    # 只按数值比对：原文可能写「10 毫克」，回答写「10mg」，单位写法不统一但数值必须对得上
    values = {v for v, _ in _NUM_UNIT.findall(answer)}
    missing = sorted(v for v in values if v not in corpus)

    cited = [int(n) for n in _CITE.findall(answer)]
    invalid = sorted({n for n in cited if n < 1 or n > len(sources)})

    return {
        "ok": not missing and not invalid,
        "numbers": len(numbers),
        "missing": missing[:6],
        "citations": len(cited),
        "invalid_citations": invalid,
    }