"""分类能力：上传归档、分类列表、改分类、检索时按分类限定。"""
from __future__ import annotations

import io

import pytest

from app.db import Base, make_engine, make_session_factory
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.retrieval import Retriever
from tests.conftest import parse_sse

HANDBOOK = """## 报销流程

差旅报销需在回程后 5 个工作日内提交，部门负责人审批，单次上限 800 元。

## 年假

入职满一年享受 5 天年假，需提前 3 天在系统里申请。
"""

CONTRACT = """## 审批

合同签署前需法务确认，付款周期 30 天，违约金按合同金额的 5% 计算。
"""


def _upload(client, name, text, category=""):
    data = {"category": category} if category else {}
    return client.post(
        "/api/documents",
        files=[("files", (name, io.BytesIO(text.encode("utf-8")), "text/markdown"))],
        data=data,
    )


# ---------- 接口层 ----------

def test_upload_keeps_category_and_lists_it(client):
    r = _upload(client, "员工手册.md", HANDBOOK, "制度")
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["ok"] and item["category"] == "制度"

    docs = client.get("/api/documents").json()
    assert docs[0]["category"] == "制度"

    cats = client.get("/api/documents/categories").json()
    assert any(c["name"] == "制度" and c["count"] == 1 for c in cats)


def test_uncategorized_upload_returns_empty_string(client):
    _upload(client, "随手记.md", "## 备注\n\n随手记一段。")
    docs = client.get("/api/documents").json()
    assert docs[0]["category"] == ""
    cats = client.get("/api/documents/categories").json()
    assert any(c["name"] == "" for c in cats)


def test_patch_moves_document_between_categories(client):
    r = _upload(client, "员工手册.md", HANDBOOK, "制度")
    doc_id = r.json()["items"][0]["id"]

    r2 = client.patch(f"/api/documents/{doc_id}", json={"category": "人力"})
    assert r2.status_code == 200
    assert r2.json()["category"] == "人力"

    docs = client.get("/api/documents").json()
    assert docs[0]["category"] == "人力"
    # 分块上的冗余字段同步了：按旧分类检索不到，按新分类能检索到
    assert not [c for c in client.get("/api/documents/categories").json() if c["name"] == "制度"]


def test_patch_unknown_document_404(client):
    assert client.patch("/api/documents/9999", json={"category": "x"}).status_code == 404


def test_chat_with_empty_category_refuses_without_calling_model(client):
    """选了不存在的分类：直接说明，不浪费时间跑检索和模型。"""
    _upload(client, "员工手册.md", HANDBOOK, "制度")
    r = client.post("/api/chat", json={"question": "报销怎么弄", "categories": ["不存在"]})
    assert r.status_code == 200
    events = parse_sse(r.text)
    sources = next(e for e in events if e["type"] == "sources")
    assert sources["refused"] is True
    assert "分类" in sources["reason"]


# ---------- 检索层 ----------

@pytest.fixture()
def two_docs(settings):
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    embedder = EmbeddingClient(settings)
    with factory() as session:
        ingest_document(session, settings, "员工手册.md", HANDBOOK, "测试", embedder, "制度")
        ingest_document(session, settings, "采购合同.md", CONTRACT, "测试", embedder, "合同")
        retriever = Retriever(refuse_threshold=0.0)
        retriever.refresh(session)
        yield retriever


def test_search_restricted_to_one_category(two_docs):
    hits = two_docs.search("审批 多久", top_k=4, restrict_categories={"制度"})
    assert hits
    assert all(h.category == "制度" for h in hits)


def test_search_restricted_to_other_category(two_docs):
    hits = two_docs.search("审批 多久", top_k=4, restrict_categories={"合同"})
    assert hits
    assert all(h.category == "合同" for h in hits)


def test_search_without_restriction_sees_both(two_docs):
    hits = two_docs.search("审批", top_k=6)
    assert {h.category for h in hits} == {"制度", "合同"}


def test_categories_are_listed(two_docs):
    assert two_docs.categories() == {"制度", "合同"}
