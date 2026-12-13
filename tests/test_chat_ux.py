"""停止生成 / 追问建议的回归测试。

这两件事都不碰检索质量，只影响"用得顺不顺手"，所以单独成文件，
跑起来也就一两百毫秒，不拖累主链路。
"""
import json

import pytest

from app.db import Base, make_engine, make_session_factory
from app.services import rag
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.llm import LLMClient
from app.services.retrieval import Retriever, RetrievedChunk


def _chunk(index: int, doc: str, section: str, text: str = "原文片段") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=index, document_id=1, document_name=doc, text=text,
        score=0.1, section=section,
    )


# ---------- 追问建议 ----------

def test_followups_come_from_sections_not_asked():
    """章节名能长成追问，但"已经问过的那一节"不能再推一遍。"""
    sources = [
        _chunk(1, "员工手册.md", "住宿标准"),
        _chunk(2, "员工手册.md", "报销流程"),
        _chunk(3, "员工手册.md", "住宿标准"),
        _chunk(4, "员工手册.md", "正文"),
    ]
    tips = rag.suggest_followups("住宿标准是多少", sources)
    assert len(tips) == 3
    assert not any("住宿标准" in t for t in tips)  # 问过了，不再推
    assert any("报销流程" in t for t in tips)
    assert any("这一节还写了什么" in t for t in tips)


def test_followups_are_empty_when_refused_or_no_sources():
    assert rag.suggest_followups("随便问", [], refused=True) == []
    assert rag.suggest_followups("随便问", []) == []


def test_followups_mention_cross_document_compare_when_multiple_docs():
    sources = [_chunk(1, "A.md", ""), _chunk(2, "B.md", "")]
    tips = rag.suggest_followups("怎么申请", sources)
    assert any("说法一样吗" in t for t in tips)
    assert len(tips) <= 3


def test_followups_prefer_answer_headings():
    """答案里的小标题优先长成追问，且不再和章节名重复一遍。"""
    sources = [_chunk(1, "方案.md", "世界设定",
                      "六步流程：检测器出候选框、双视角检测、合并同类框；效果见下表。")]
    answer = "### 六步流程\n1. 检测……\n\n效果上 Recall 提升到 66.1%。"
    tips = rag.suggest_followups("流程怎么走", sources, answer=answer)
    assert tips[0].startswith("「六步流程」")
    # 小标题占第一条；第二条可以补真实章节，但不能把同一个小标题再说一遍
    assert sum("六步流程" in t for t in tips) == 1


def test_followups_skip_headings_not_in_source():
    """模型自己起的小标题，原文里没有这个说法，就不做成追问——点进去必然是"没有这一节"。"""
    sources = [_chunk(1, "小说.md", "正文", "洛川蹲下身，检查格伦的手臂。")]
    answer = "### 核心矛盾：阿岚是谁\n有人把她的存在抹掉了。"
    tips = rag.suggest_followups("核心矛盾是什么", sources, answer=answer)
    assert not any("核心矛盾：阿岚是谁" in t for t in tips)


def test_meta_question_is_not_answered_from_library():
    """“你好，你都能做什么”属于自我介绍，不能端着小说去回答，也就没有追问。"""
    from app.services.query import quick_intent
    assert quick_intent("你好，你都能做什么") == "meta"
    assert quick_intent("你都会什么") == "meta"
    # 半句混合的照旧当正经问题
    assert quick_intent("你能做什么，顺便查下报销标准") == "ask"


def test_followup_frame_is_unwrapped_before_search():
    """追问按钮发出去的话，检索时只认书名号里那几个字。"""
    assert rag._unframe_followup("「住宿标准」这节还写了什么？") == "住宿标准这部分内容具体讲了什么"
    assert rag._unframe_followup("住宿标准是多少") == "住宿标准是多少"


def test_followup_click_reuses_previous_sources(client):
    """点追问不重新检索：沿用上一条回答的资料，所以不会撞"库里没有"。"""
    from tests.conftest import parse_sse

    client.post("/api/documents/seed")
    ev1 = parse_sse(
        client.post("/api/chat", json={"question": "示例必利的用法用量是什么？"}).text
    )
    first_ids = [s["chunk_id"] for s in ev1[0]["sources"]]
    done = ev1[-1]

    ev2 = parse_sse(
        client.post(
            "/api/chat",
            json={
                "question": "「用法用量」能再详细说说吗？",
                "conversation_id": done["conversation_id"],
                "followup_from": done["message_id"],
            },
        ).text
    )
    assert ev2[0]["sources"], ev2[0]
    assert ev2[0]["refused"] is False
    # 同一批段落，编号也对得上，引用不会指错地方
    assert set(first_ids) & {s["chunk_id"] for s in ev2[0]["sources"]}
    assert any(e["type"] == "delta" for e in ev2)


def test_followup_from_other_conversation_is_ignored(client):
    """来源对不上（换了会话）时退回正常检索，不许拿别的话题的段落来答。"""
    from tests.conftest import parse_sse

    client.post("/api/documents/seed")
    ev1 = parse_sse(
        client.post("/api/chat", json={"question": "示例必利的用法用量是什么？"}).text
    )
    first_ids = [s["chunk_id"] for s in ev1[0]["sources"]]
    done = ev1[-1]
    ev2 = parse_sse(
        client.post(
            "/api/chat",
            json={"question": "住宿标准是多少", "followup_from": done["message_id"]},
        ).text
    )
    # 换了会话就该重新检索，不能再拿上一轮的段落充数
    assert ev2[0]["refused"] is True or not set(first_ids) >= {
        s["chunk_id"] for s in ev2[0]["sources"]
    }


def test_intent_classify_common_questions():
    """问助手本身、问日常事、问资料，三种意图各归各位。"""
    from app.services.intent import classify

    assert classify("你能帮我干什么") == "meta"
    assert classify("我想知道你都能做什么") == "meta"
    assert classify("你都有什么能力") == "meta"
    assert classify("库里都有哪些资料") == "meta"
    assert classify("今天天气怎么样") == "daily"
    assert classify("能不能给我讲个笑话") == "daily"
    assert classify("第 3 页写了什么") == "kb"
    assert classify("示例必利的用法用量") == "kb"
    # 长句里的"天气"不算闲聊：那是在问资料里的影响
    assert classify("今天天气对药品储存的影响") == "kb"


def test_meta_question_answered_without_sources(client):
    """问“你能帮我干什么”不该翻库，更不该回“材料里没有”。"""
    from tests.conftest import parse_sse

    client.post("/api/documents/seed")
    ev = parse_sse(client.post("/api/chat", json={"question": "你能帮我干什么"}).text)
    src = next(e for e in ev if e["type"] == "sources")
    assert src["sources"] == [] and src["refused"] is False
    answer = "".join(e["text"] for e in ev if e["type"] == "delta")
    assert "材料里没有" not in answer
    assert "[1]" not in answer


def test_daily_question_answered_without_retrieval(client):
    """要个笑话也不用检索，直接答。"""
    from tests.conftest import parse_sse

    client.post("/api/documents/seed")
    ev = parse_sse(client.post("/api/chat", json={"question": "能不能给我讲个笑话"}).text)
    src = next(e for e in ev if e["type"] == "sources")
    assert src["sources"] == [] and src["refused"] is False
    assert any(e["type"] == "delta" for e in ev)


def test_miss_falls_back_to_general_answer_with_label(client):
    """库里确实没有、又没指着某份资料：用通用知识答，但要标明来路。"""
    from tests.conftest import parse_sse

    client.post("/api/documents/seed")
    ev = parse_sse(
        client.post("/api/chat", json={"question": "薛定谔的猫是怎么回事"}).text
    )
    answer = "".join(e["text"] for e in ev if e["type"] == "delta")
    assert "通用知识" in answer
    src = next(e for e in ev if e["type"] == "sources")
    assert src["sources"] == []


def test_refusal_kept_when_question_points_at_a_document(client):
    """明说“这份资料第 9 页”时，库里没有就老老实实说没有，不拿通用知识糊。"""
    from tests.conftest import parse_sse

    client.post("/api/documents/seed")
    ev = parse_sse(
        client.post("/api/chat", json={"question": "这份资料第 9 页写了什么"}).text
    )
    src = next(e for e in ev if e["type"] == "sources")
    answer = "".join(e["text"] for e in ev if e["type"] == "delta")
    assert src["refused"] is True
    assert "通用知识" not in answer


# ---------- 停止生成 ----------

@pytest.fixture()
def small_index(settings):
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with factory() as session:
        ingest_document(
            session, settings, "住宿制度.md",
            "## 住宿标准\n\n一线城市每晚不超过五百元。二线城市不超过三百五十元。",
            "测试", EmbeddingClient(settings),
        )
        retriever = Retriever()
        retriever.refresh(session)
        yield session, retriever


def test_stop_flag_cuts_stream_and_saves_partial(settings, small_index):
    session, retriever = small_index
    rid = "r-test-stop"
    rag.request_stop(rid)  # 模拟用户已经按了停止

    events = list(rag.answer_stream(
        session, settings, retriever, EmbeddingClient(settings), LLMClient(settings),
        "住宿标准是多少", None, request_id=rid,
    ))
    done = [json.loads(e[6:]) for e in events if e.startswith("data:")][-1]
    assert done["type"] == "done"
    assert done["stopped"] is True
    assert done["followups"] == []      # 停了就不推追问
    # 标记用完就清，字典不会越积越大
    assert rid not in rag._STOP_FLAGS


def test_without_stop_the_stream_completes_with_followups(settings, small_index):
    session, retriever = small_index
    events = list(rag.answer_stream(
        session, settings, retriever, EmbeddingClient(settings), LLMClient(settings),
        "住宿标准是多少", None, request_id="r-test-finish",
    ))
    done = [json.loads(e[6:]) for e in events if e.startswith("data:")][-1]
    assert done["stopped"] is False
    assert isinstance(done["followups"], list)


def test_stop_endpoint_accepts_request_id(client):
    resp = client.post("/api/chat/stop", json={"request_id": "r-http-test"})
    assert resp.status_code == 200
    assert resp.json()["stopping"] is True
