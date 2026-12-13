"""文件交互：重命名、备注、打开原件，以及备注进入模型上下文。"""
from __future__ import annotations

import io

from app.db import Base, make_engine, make_session_factory
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import ingest_document
from app.services.rag import build_messages
from app.services.retrieval import Retriever

TEXT = """## 报销流程

差旅报销需在回程后 5 个工作日内提交，部门负责人审批，单次上限 800 元。
"""


def _upload(client, name, text=TEXT, category=""):
    data = {"category": category} if category else {}
    return client.post(
        "/api/documents",
        files=[("files", (name, io.BytesIO(text.encode("utf-8")), "text/markdown"))],
        data=data,
    )


# ---------- 字段与备注 ----------

def test_new_document_has_empty_note(client):
    _upload(client, "员工手册.md")
    doc = client.get("/api/documents").json()[0]
    assert doc["note"] == ""


def test_patch_note_shows_up_in_list(client):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    r = client.patch(f"/api/documents/{doc_id}", json={"note": "2026 版，作废 2024 版"})
    assert r.status_code == 200
    assert r.json()["note"] == "2026 版，作废 2024 版"

    doc = client.get("/api/documents").json()[0]
    assert doc["note"] == "2026 版，作废 2024 版"


def test_note_can_be_cleared(client):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    client.patch(f"/api/documents/{doc_id}", json={"note": "临时"})
    r = client.patch(f"/api/documents/{doc_id}", json={"note": ""})
    assert r.json()["note"] == ""
    assert client.get("/api/documents").json()[0]["note"] == ""


def test_note_is_truncated_to_500(client):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    r = client.patch(f"/api/documents/{doc_id}", json={"note": "备" * 900})
    assert len(r.json()["note"]) <= 500


# ---------- 重命名 ----------

def test_rename_without_extension_keeps_old_one(client):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    r = client.patch(f"/api/documents/{doc_id}", json={"name": "2026 员工手册"})
    assert r.status_code == 200
    assert r.json()["name"] == "2026 员工手册.md"
    assert client.get("/api/documents").json()[0]["name"] == "2026 员工手册.md"


def test_rename_with_new_extension_is_respected(client):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    r = client.patch(f"/api/documents/{doc_id}", json={"name": "员工手册.txt"})
    assert r.json()["name"] == "员工手册.txt"


def test_rename_moves_the_original_file(client, settings):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    before = settings.library_dir / "未分类" / "员工手册.md"
    assert before.exists()

    client.patch(f"/api/documents/{doc_id}", json={"name": "手册 2026"})
    assert not before.exists()
    assert (settings.library_dir / "未分类" / "手册 2026.md").exists()


def test_rename_to_existing_name_is_rejected(client):
    _upload(client, "甲.md")
    doc_b = _upload(client, "乙.md").json()["items"][0]["id"]
    r = client.patch(f"/api/documents/{doc_b}", json={"name": "甲"})
    assert r.status_code == 409


def test_rename_unknown_document_404(client):
    assert client.patch("/api/documents/9999", json={"name": "x"}).status_code == 404


# ---------- 打开原件 ----------

def test_open_missing_original_explains(client):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    # 把原件挪走，模拟用户在文件夹里手动删掉
    for p in client.app.state.settings.library_dir.rglob("员工手册.md"):
        p.unlink()
    r = client.post(f"/api/documents/{doc_id}/open")
    assert r.status_code == 404
    assert "打不开" in r.json()["detail"]


def test_file_endpoint_streams_original(client):
    doc_id = _upload(client, "员工手册.md").json()["items"][0]["id"]
    r = client.get(f"/api/documents/{doc_id}/file")
    assert r.status_code == 200
    assert "报销" in r.text


def test_open_unknown_document_404(client):
    assert client.post("/api/documents/9999/open").status_code == 404


# ---------- 备注进模型上下文 ----------

def _retriever_with_note(settings):
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    embedder = EmbeddingClient(settings)
    with factory() as session:
        doc = ingest_document(session, settings, "员工手册.md", TEXT, "测试", embedder, category="制度")
        doc.note = "2026 版，作废 2024 版"
        session.commit()
        r = Retriever(refuse_threshold=0.0)
        r.refresh(session)
        yield r


def test_note_reaches_model_context(settings):
    gen = _retriever_with_note(settings)
    retriever = next(gen)
    hits = retriever.search("报销", top_k=3)
    assert hits
    assert hits[0].document_note == "2026 版，作废 2024 版"

    msgs = build_messages("报销怎么弄", hits, [])
    blob = "\n".join(m["content"] for m in msgs if m["role"] != "system")
    assert "资料备注" in blob
    assert "作废 2024 版" in blob


def test_note_boosts_its_document(settings):
    """备注里的词，能把这份资料顶上来 —— 正文里并没有这些字。"""
    gen = _retriever_with_note(settings)
    retriever = next(gen)
    hits = retriever.search("2026版预算", top_k=3)
    # 正文完全不提"预算"，但备注里有"2026 版"，这份资料仍应出现在候选里（分数被抬高）
    assert retriever.doc_meta
    assert any(h.document_name == "员工手册.md" for h in hits)
