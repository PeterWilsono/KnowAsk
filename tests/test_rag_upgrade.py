"""RAG 改造后的回归测试：结构化切块、药品识别、改写、过滤、拒答、校验。"""
from types import SimpleNamespace

import pytest

from app.db import Base, make_engine, make_session_factory
from app.services.chunking import extract_product, split_sections
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.query import detect_drugs, rewrite
from app.services.retrieval import Retriever
from app.services.validation import check_answer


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
    text = "## 适应症\n\n用于消化不良。\n\n## 用法用量\n\n一次 10 毫克，一日 3 次。"
    pieces = split_sections(text, size=500)
    assert [p.section for p in pieces] == ["适应症", "用法用量"]
    assert "10 毫克" in pieces[1].text


def test_split_sections_parent_is_whole_chapter():
    long_body = "用法说明。" * 200  # 远超 500 字，会被切成多块
    pieces = split_sections(f"## 用法用量\n\n{long_body}", size=300, overlap=0)
    assert len(pieces) > 1
    # 每个子块的 parent 都指向整节，保证回答阶段能拿到完整剂量信息
    assert all(len(p.parent) > len(p.text) for p in pieces)


def test_split_sections_table_not_broken():
    table = "| 年龄 | 剂量 |\n| --- | --- |\n| 3 岁 | 5mg |\n| 6 岁 | 10mg |"
    pieces = split_sections(f"## 用法用量\n\n{table}", size=40, overlap=0)
    assert any("年龄" in p.text and "10mg" in p.text for p in pieces)


def test_extract_product():
    assert extract_product("枸橼酸示例必利片-安胃宁.md") == "示例必利"
    assert extract_product("示例他定口崩片.md") == "示例他定"
    assert extract_product("示例通窍颗粒.md") == "示例通窍"


# ---------- 查询理解 ----------

def test_detect_drugs_by_brand_name():
    # 别名不写死在代码里，而是从文件名学（"示例立酮片-安胃平" → 安胃平→示例立酮）
    from app.services import domains

    learned = domains.learn_aliases(
        ["示例立酮片-安胃平.md", "枸橼酸示例必利片-安胃宁.md"]
    )
    domains.set_library_aliases(learned)
    try:
        known = {"示例必利", "示例立酮", "示例雷定", "示例他定", "示例通窍"}
        assert detect_drugs("安胃平怎么吃", known) == {"示例立酮"}
        assert detect_drugs("安胃宁一次吃多少", known) == {"示例必利"}
    finally:
        domains.set_library_aliases({})


def test_rewrite_followup_uses_history():
    known = {"示例必利"}
    history = [{"role": "user", "content": "示例必利是治什么的？"},
               {"role": "assistant", "content": "治消化不良。"}]
    rewritten, drugs = rewrite("那用法用量呢？", history, known)
    assert "示例必利" in rewritten
    assert drugs == {"示例必利"}


def test_rewrite_keeps_independent_question():
    known = {"示例必利"}
    question, _ = rewrite("示例必利有什么不良反应", [], known)
    assert question == "示例必利有什么不良反应"


# ---------- 检索与拒答 ----------

def test_drug_filter_blocks_other_drugs(index):
    out = index.search_pipeline("示例必利一次吃多少毫克", [], top_k=4)
    assert out.refused is False
    assert {c.product for c in out.top} == {"示例必利"}


def test_refuse_when_drug_not_in_library(index):
    out = index.search_pipeline("阿司匹林一次吃多少", [], top_k=4)
    assert out.refused is True
    assert "阿司匹林" in out.refuse_reason


def test_section_intent_ranks_right_chapter(index):
    out = index.search_pipeline("示例雷定的不良反应有哪些", [], top_k=4)
    assert out.top[0].section == "不良反应"


def test_confusable_pair_not_mixed(index):
    """问示例必利的规格，不应把示例立酮的 10mg 当成答案。"""
    out = index.search_pipeline("示例必利的规格是多少", [], top_k=4)
    joined = "\n".join(c.text for c in out.top)
    assert "5mg" in joined
    assert all(c.product == "示例必利" for c in out.top)


def test_parent_text_available(index):
    out = index.search_pipeline("示例必利的不良反应", [], top_k=1)
    assert out.top[0].parent_text
    assert len(out.top[0].parent_text) >= len(out.top[0].text)


# ---------- 生成校验 ----------

def _src(text, parent=None):
    return SimpleNamespace(text=text, parent_text=parent or text)


def test_validation_passes_when_numbers_match():
    result = check_answer("一次 10mg，一日 3 次 [1]", [_src("一次 10mg，一日 3 次")])
    assert result["ok"] is True
    assert result["missing"] == []


def test_validation_flags_invented_dose():
    result = check_answer("一次 7.5mg [1]", [_src("一次 10mg")])
    assert result["ok"] is False
    assert "7.5" in result["missing"]


def test_validation_flags_bad_citation():
    result = check_answer("一次 10mg [3]", [_src("一次 10mg")])
    assert result["ok"] is False
    assert result["invalid_citations"] == [3]