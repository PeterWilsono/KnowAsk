"""库外主题闸门（默认关闭，TOPIC_GUARD=1 才启用）。

用途只有一个：用户问的对象在库里完全没有时，直接说"没有"，而不是拿相近
资料的段落硬凑答案。哪些名字算"对象"取决于装了哪个领域包——通用包里这份
名单是空的（通用资料的对象太杂，列不完），所以默认不产生任何拦截。
"""
from __future__ import annotations

from . import domains


def out_of_scope(query: str, known_products: set[str]) -> str | None:
    """query 里点名、但不属于库里任何一份资料的对象，返回那个名字。"""
    for term in domains.out_of_scope_terms():
        if term in query and term not in known_products:
            return term
    return None
