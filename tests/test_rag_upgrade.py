"""RAG 改造后的回归测试：结构化切块、主题识别、改写、过滤、拒答、校验。"""
from types import SimpleNamespace

import pytest

from app.db import Base, make_engine, make_session_factory
from app.services.chunking import extract_product, split_sections
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.query import detect_topics, rewrite
from app.services.retrieval import Retriever
from app.services.validation import check_answer

KNOWN = {"员工手册", "差旅报销标准", "产品A技术参数", "产品B技术参数", "项目验收规范"}


@pytest.fixture()
def index(settings):
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    embedder = EmbeddingClient(settings)
    with factory() as session:
        for path in sorted(settings.seeds_dir.glob("*.md")):
            ingest_document(
                session, settings, path.name,
                path.read_text(encoding="utf-8"), "测试", embedder,
            )
        # 这道闸门在通用版里默认关闭；这里显式打开，专门验证它的行为
        retriever = Retriever(refuse_threshold=settings.refuse_threshold, topic_guard=True)
        retriever.refresh(session)
        yield retriever


# ---------- 结构化切块 ----------

def test_split_sections_keeps_section_title():
    text = "## 年假\n\n满 1 年 5 天。\n\n## 加班\n\n休息日加班按 2 倍计算。"
    pieces = split_sections(text, size=500)
    assert [p.section for p in pieces] == ["年假", "加班"]
    assert "2 倍" in pieces[1].text


def test_split_sections_parent_is_whole_chapter():
    long_body = "加班说明。" * 200  # 远超 500 字，会被切成多块
    pieces = split_sections(f"## 加班\n\n{long_body}", size=300, overlap=0)
    assert len(pieces) > 1
    # 每个子块的 parent 都指向整节，保证回答阶段能拿到完整信息
    assert all(len(p.parent) > len(p.text) for p in pieces)


def test_split_sections_table_not_broken():
    table = "| 城市档次 | 每晚上限 |\n| --- | --- |\n| 一线城市 | 600 元 |\n| 二线城市 | 450 元 |"
    pieces = split_sections(f"## 住宿\n\n{table}", size=40, overlap=0)
    assert any("城市档次" in p.text and "450 元" in p.text for p in pieces)


def test_extract_product():
    assert extract_product("产品A技术参数.md") == "产品A技术参数"
    assert extract_product("员工手册-2024版.md") == "员工手册"
    assert extract_product("项目验收规范（试行）.md") == "项目验收规范"


# ---------- 查询理解 ----------

def test_detect_topics_by_alias():
    assert detect_topics("产品A的功耗是多少", KNOWN) == {"产品A技术参数"}
    assert detect_topics("报销标准里住宿怎么算", KNOWN) == {"差旅报销标准"}
    # 库外的东西不该被认成库里的资料
    assert detect_topics("产品C的功耗是多少", KNOWN) == set()


def test_rewrite_followup_uses_history():
    known = {"产品A技术参数"}
    history = [{"role": "user", "content": "产品A是什么？"},
               {"role": "assistant", "content": "面向办公场景的桌面终端。"}]
    rewritten, topics = rewrite("那接口呢？", history, known)
    assert "产品A技术参数" in rewritten
    assert topics == {"产品A技术参数"}


def test_rewrite_keeps_independent_question():
    known = {"产品A技术参数"}
    question, _ = rewrite("产品A支持哪些系统", [], known)
    assert question == "产品A支持哪些系统"


# ---------- 检索与拒答 ----------

def test_topic_filter_blocks_other_docs(index):
    out = index.search_pipeline("产品A的整机功耗是多少", [], top_k=4)
    assert out.refused is False
    assert {c.product for c in out.top} == {"产品A技术参数"}


def test_refuse_when_topic_not_in_library(index):
    out = index.search_pipeline("飞书怎么创建群", [], top_k=4)
    assert out.refused is True
    assert "飞书" in out.refuse_reason


def test_section_intent_ranks_right_chapter(index):
    out = index.search_pipeline("年假怎么申请", [], top_k=4)
    assert out.top[0].section == "年假"


def test_confusable_pair_not_mixed(index):
    """问产品A的功耗，不应把产品B的 90W 当成答案。"""
    out = index.search_pipeline("产品A的整机功耗是多少", [], top_k=4)
    joined = "\n".join(c.text for c in out.top)
    assert "45W" in joined
    assert all(c.product == "产品A技术参数" for c in out.top)


def test_parent_text_available(index):
    out = index.search_pipeline("产品A的售后政策", [], top_k=1)
    parent, text = out.top[0].parent_text, out.top[0].text
    assert parent
    # 回答阶段要拿到「整节原文」：短节时整节就等于这一块，长节时这一块是整节的一部分
    assert parent in text or text in parent


# ---------- 生成校验 ----------

def _src(text, parent=None):
    return SimpleNamespace(text=text, parent_text=parent or text)


def test_validation_passes_when_numbers_match():
    result = check_answer("报修后 48 小时内响应 [1]", [_src("报修后 48 小时内响应")])
    assert result["ok"] is True
    assert result["missing"] == []


def test_validation_flags_invented_number():
    result = check_answer("报修后 72 小时内响应 [1]", [_src("报修后 48 小时内响应")])
    assert result["ok"] is False
    assert "72" in result["missing"]


def test_validation_flags_bad_citation():
    result = check_answer("报修后 48 小时内响应 [3]", [_src("报修后 48 小时内响应")])
    assert result["ok"] is False
    assert result["invalid_citations"] == [3]
