import pytest

from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.retrieval import Retriever, RetrievedChunk, tokenize

DOCS = {
    "产品A技术参数.md": "产品A 是面向办公与研发场景的桌面终端，整机功耗 45W，内存 16GB，存储 512GB。机身共 2 个 USB-C 接口、2 个 USB-A 接口、1 个 HDMI 输出接口。支持 Windows 11、macOS 13 与 Ubuntu 22.04。",
    "产品B技术参数.md": "产品B 是同系列进阶型号，面向图形处理场景，整机功耗 90W，内存 32GB，存储 1TB。机身共 3 个 USB-C 接口、2 个 HDMI 输出接口。支持 Windows 11 与 Ubuntu 22.04，不提供 macOS 驱动。",
    "项目验收规范.md": "项目验收分初验、试运行与终验三步。试运行期为 14 个自然日。验收责任：项目经理负责组织，客户方项目负责人签字，质量部抽检比例不低于 20%。终验申请后 10 个工作日内组织评审。",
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
    tokens = tokenize("产品A整机功耗45W")
    assert "产品A" in tokens or "产品" in tokens
    assert any("45" in t for t in tokens)


def test_search_product_a(retriever):
    results = retriever.search("产品A的整机功耗是多少", top_k=2)
    assert results
    assert results[0].document_name == "产品A技术参数.md"


def test_search_product_b(retriever):
    results = retriever.search("内存 32GB 的型号是哪个", top_k=2)
    assert results
    assert results[0].document_name == "产品B技术参数.md"


def test_search_acceptance(retriever):
    results = retriever.search("项目验收由谁负责", top_k=2)
    assert results
    assert results[0].document_name == "项目验收规范.md"


def test_search_empty_query(retriever):
    assert retriever.search("", top_k=4) == []
    assert retriever.search("   ", top_k=4) == []


def test_search_no_match(retriever):
    assert retriever.search("怎样给猫剪指甲", top_k=4) == []


def test_empty_retriever():
    r = Retriever()
    assert r.search("任意问题") == []


def test_refresh_after_delete(app, retriever):
    from app.models import Document

    with app.state.session_factory() as session:
        doc = session.query(Document).filter_by(name="产品B技术参数.md").one()
        session.delete(doc)
        session.commit()
        retriever.refresh(session)
    results = retriever.search("内存 32GB 的型号是哪个", top_k=3)
    assert all(r.document_name != "产品B技术参数.md" for r in results)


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
            "被遗忘的乐章.docx",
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
    assert {c.document_name for c in outcome.top} == {"被遗忘的乐章.docx"}


def test_overview_uses_selected_scope_when_question_is_generic(novel_retriever):
    """只说「内容讲的是什么」，但用户已经把范围圈在「小说」上，也该按概览处理。"""
    outcome = novel_retriever.search_pipeline(
        "内容讲的是什么", [], top_k=6, recall_k=50, categories=["小说"]
    )
    assert outcome.overview is True
    assert {c.document_name for c in outcome.top} == {"被遗忘的乐章.docx"}


def test_overview_not_triggered_by_plain_question(novel_retriever):
    """「总结一下产品A的接口」这种具体问题不能被当成"概括整份资料"。"""
    outcome = novel_retriever.search_pipeline("总结一下产品A的接口", [], top_k=6, recall_k=50)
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