import pytest

from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.retrieval import Retriever, RetrievedChunk, add_words, tokenize

DOCS = {
    "示例必利.md": "枸橼酸示例必利片（安胃宁）用于功能性消化不良、慢性胃炎引起的烧心、嗳气、恶心、呕吐、早饱、上腹胀。成人通常用量为一日3次，每次5mg（1片），饭前或饭后口服。",
    "示例他定.md": "示例他定口崩片用于成年人和青少年（12岁及以上）荨麻疹的对症治疗。每日一次，每次20mg（2片）。应在进食食物或果汁前1小时或进食后2小时服用。",
    "示例通窍.md": "示例通窍颗粒用于急性鼻窦炎引起的鼻塞、流涕，开水冲服，一次15g，一日3次，运动员慎用。",
}


@pytest.fixture()
def retriever(app):
    with app.state.session_factory() as session:
        embedder = EmbeddingClient(app.state.settings)
        for name, text in DOCS.items():
            ingest_document(session, app.state.settings, name, text, "测试", embedder)
        r = Retriever()
        r.refresh(session)
        return r


def test_tokenize_chinese():
    add_words(["示例必利"])
    tokens = tokenize("示例必利片5mg")
    assert "示例必利" in tokens
    assert any("5" in t for t in tokens)


def test_search_mosapride(retriever):
    results = retriever.search("示例必利一天吃几次", top_k=2)
    assert results
    assert results[0].document_name == "示例必利.md"


def test_search_bilastine(retriever):
    results = retriever.search("荨麻疹每日一次20mg是什么药", top_k=2)
    assert results
    assert results[0].document_name == "示例他定.md"


def test_search_biyuan(retriever):
    results = retriever.search("急性鼻窦炎鼻塞流涕用什么中成药", top_k=2)
    assert results
    assert results[0].document_name == "示例通窍.md"


def test_search_empty_query(retriever):
    assert retriever.search("", top_k=4) == []
    assert retriever.search("   ", top_k=4) == []


def test_search_no_match(retriever):
    assert retriever.search("量子计算机显卡驱动", top_k=4) == []


def test_empty_retriever():
    r = Retriever()
    assert r.search("任意问题") == []


def test_refresh_after_delete(app, retriever):
    from app.models import Document

    with app.state.session_factory() as session:
        doc = session.query(Document).filter_by(name="示例他定.md").one()
        session.delete(doc)
        session.commit()
        retriever.refresh(session)
    results = retriever.search("荨麻疹每日一次20mg是什么药", top_k=3)
    assert all(r.document_name != "示例他定.md" for r in results)


# 一份"正文里一个书名都不出现"的长篇，用来还原用户的真实提问：
# 问「小说讲的是什么」，正文里没有"小说"两个字，靠关键词检索永远召不回。
_NOVEL_LINES = [
    "海风把钟楼的铜舌吹得发烫，少年抬头时正撞上一整片碎金似的云。",
    "她提着一盏裂了缝的灯，从石阶下面走上来，鞋底沾着深蓝色的泥。",
    "镇上的人说那口井在夜里会唱，谁凑近听，第二天就会忘记一个名字。",
    "他数了七遍台阶，第八级始终不存在，好像被谁用橡皮轻轻擦掉了。",
    "老人把一枚铜哨推过桌面，说吹响它的人得先欠下一笔说不清的债。",
]


def _novel_text(times: int = 26) -> str:
    out = []
    for i in range(times):
        out.append(f"第{i + 1}节 " + "".join(_NOVEL_LINES[i % len(_NOVEL_LINES):] + _NOVEL_LINES[:i % len(_NOVEL_LINES)]))
    return "\n\n".join(out)


@pytest.fixture()
def novel_retriever(app):
    with app.state.session_factory() as session:
        embedder = EmbeddingClient(app.state.settings)
        ingest_document(
            session,
            app.state.settings,
            "无名之城.docx",
            _novel_text(),
            embedder=embedder,
            category="小说",
        )
        for name, text in DOCS.items():
            ingest_document(
                session, app.state.settings, name, text, embedder=embedder, category="通用"
            )
        r = Retriever()
        r.refresh(session)
        return r


def test_overview_question_hits_the_named_category(novel_retriever):
    """问「小说内容讲的是什么」：应该直接概括小说，而不是被关键词带偏去别的资料。"""
    outcome = novel_retriever.search_pipeline("小说内容讲的是什么", [], top_k=6, recall_k=50)
    assert outcome.overview is True
    assert outcome.refused is False
    assert outcome.top
    assert {c.document_name for c in outcome.top} == {"无名之城.docx"}


def test_overview_uses_selected_scope_when_question_is_generic(novel_retriever):
    """只说「内容讲的是什么」，但用户已经把范围圈在「小说」上，也该按概览处理。"""
    outcome = novel_retriever.search_pipeline(
        "内容讲的是什么", [], top_k=6, recall_k=50, categories=["小说"]
    )
    assert outcome.overview is True
    assert {c.document_name for c in outcome.top} == {"无名之城.docx"}


def test_overview_not_triggered_by_plain_question(novel_retriever):
    """「总结一下示例必利用量」这种具体问题不能被当成"概括整份资料"。"""
    outcome = novel_retriever.search_pipeline("总结一下示例必利的用量", [], top_k=6, recall_k=50)
    assert outcome.overview is False


def test_overview_samples_more_than_the_opening(novel_retriever):
    """抽样要撒到全文，不能只给开头几段——否则概括只剩开头。"""
    outcome = novel_retriever.search_pipeline("小说内容讲的是什么", [], top_k=6, recall_k=50)
    ids = [c.chunk_id for c in outcome.top]
    assert len(ids) >= 5
    assert max(ids) - min(ids) > 10  # 首尾都取到了


def test_dedupe_keeps_sample_chunks_when_section_is_the_same():
    """同一 section（小说全叫「正文」）在概览模式下不能被去重压成一条。"""
    from app.services.rag import dedupe_sources

    chunks = [
        RetrievedChunk(chunk_id=i, document_id=1, document_name="n.docx", text=f"段{i}", score=0, section="正文")
        for i in range(1, 6)
    ]
    assert len(dedupe_sources(chunks, limit=10, by_section=True)) == 1
    assert len(dedupe_sources(chunks, limit=10, by_section=False)) == 5