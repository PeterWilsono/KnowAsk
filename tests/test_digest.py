# -*- coding: utf-8 -*-
"""「解读」：每份资料压成一页卡片，卡片里的名字/备注必须跟知识库一致。"""
from __future__ import annotations

import json

from app.models import DocDigest, Document
from app.services import digest as engine


def _upload(client, name: str, text: str, category: str = "") -> dict:
    resp = client.post(
        "/api/documents",
        files=[("files", (name, text.encode("utf-8"), "text/plain"))],
        data={"category": category},
    )
    assert resp.status_code == 200, resp.text
    item = resp.json()["items"][0]
    assert item["ok"], item
    return item


def _flush(client, app) -> None:
    """把后台解读队列跑完再断言，避免测试跟线程抢时间。"""
    for _ in range(200):
        if not engine.busy_ids():
            break
        import time

        time.sleep(0.05)


def test_digest_cards_follow_document_metadata(client, app):
    _upload(client, "报销制度.txt", "## 差旅报销\n市内交通单次不超过 80 元，凭票报销。\n## 住宿\n一线城市每晚 600 元。")
    _flush(client, app)

    body = client.get("/api/digest").json()
    assert body["stats"]["docs"] == 1
    card = body["items"][0]
    assert card["name"] == "报销制度.txt"
    assert card["digest"]["status"] == "ok"
    assert card["digest"]["one_liner"]          # 没配模型也要有本地摘要，不能空着
    assert card["created_at"]                   # 上传时间必须有
    assert card["digest"]["parsed_at"]          # 解读时间必须有

    # 知识库改名 + 写备注 → 解读页立刻跟着变（同一条记录，不存第二份名字）
    doc_id = card["id"]
    resp = client.patch(f"/api/documents/{doc_id}", json={"name": "差旅报销制度", "note": "2026 版"})
    assert resp.status_code == 200, resp.text
    card2 = client.get("/api/digest").json()["items"][0]
    assert card2["name"] == "差旅报销制度.txt"
    assert card2["note"] == "2026 版"


def test_converted_time_shows_on_card(client, app, settings):
    _upload(client, "季度报告.txt", "## 结论\n三季度覆盖 14 家医院。")
    _flush(client, app)
    # 模拟「转格式」里已经转过一份：卡片的转格式时间应指向这个文件
    settings.convert_dir.mkdir(parents=True, exist_ok=True)
    (settings.convert_dir / "季度报告.pptx").write_bytes(b"x" * 64)

    card = client.get("/api/digest").json()["items"][0]
    assert card["converted"]["at"]
    assert "PPTX" in card["converted"]["formats"]


def test_parse_missing_skips_ready(client, app):
    _upload(client, "制度.txt", "## 一\n第一条 适用范围。")
    _flush(client, app)
    resp = client.post("/api/digest/parse", json={"mode": "missing"})
    assert resp.status_code == 200
    assert resp.json()["queued"] == 0


def test_suggestions_come_from_documents_and_fall_back(client, app):
    empty = client.get("/api/digest/suggestions").json()
    assert len(empty["questions"]) == 3
    assert empty["from_docs"] is False

    _upload(client, "入职流程.txt", "## 报到\n第一天到人事部交材料。\n## 试用期\n三个月考核。")
    _flush(client, app)
    body = client.get("/api/digest/suggestions").json()
    assert len(body["questions"]) == 3
    for q in body["questions"]:
        assert 6 <= len(q) <= 42


def test_kb_map_is_compact(app, client):
    """给模型的资料地图必须有上限：不然资料一多，上下文就被摘要吃满。"""
    from sqlalchemy.orm import Session

    factory = app.state.session_factory
    with factory() as session:
        for i in range(30):
            doc = Document(name=f"资料{i}.txt", source="上传")
            session.add(doc)
            session.flush()
            session.add(DocDigest(document_id=doc.id, status="ok",
                                  one_liner="这是一句很长的摘要" * 6, points="[]", tags="[]",
                                  outline="[]", questions="[]"))
        session.commit()
        lines = engine.kb_map(session)
    assert 0 < len(lines) <= 10
    assert sum(len(x) for x in lines) <= 950


def test_digest_survives_document_delete(client, app):
    from app.models import DocDigest
    from sqlalchemy import func, select

    item = _upload(client, "临时.txt", "## 一\n只有一句话。")
    _flush(client, app)
    assert client.delete(f"/api/documents/{item['id']}").status_code == 200
    with app.state.session_factory() as session:
        left = session.execute(select(func.count(DocDigest.id))).scalar()
    assert left == 0


def test_digest_parses_json_wrapped_in_fence():
    raw = '```json\n{"one_liner":"报销标准","kind":"制度流程","points":["市内 80 元"],"detail":"第一段。\\n\\n第二段。","facts":["每晚 600 元"],"tags":["差旅","报销"],"outline":["住宿"],"questions":["住宿上限多少？"]}\n```'
    data = engine._normalize(engine._parse_json(raw))
    assert data["one_liner"] == "报销标准"
    assert data["kind"] == "制度流程"
    assert data["points"] == ["市内 80 元"]
    assert data["facts"] == ["每晚 600 元"]
    assert data["detail"].count("\n\n") == 1
    assert data["questions"] == ["住宿上限多少？"]


def test_digest_normalize_clamps_bad_values():
    data = engine._normalize({
        "one_liner": "x" * 300,
        "kind": "不认识的类型",
        "points": "一条、两条、三条、四条、五条、六条",
        "detail": ["- 第一段内容", "- 第二段内容"],
        "facts": ["a" * 100],
        "tags": ["a", "a", "b"],
        "outline": None,
        "questions": "不是列表",
    })
    assert len(data["one_liner"]) <= 90
    assert data["kind"] == "通用资料"
    assert len(data["points"]) == 5
    # 列表当 detail 收下时要拼成段落，项目符号要去掉
    assert "第一段内容" in data["detail"] and "- 第一段" not in data["detail"]
    assert len(data["facts"][0]) <= 30
    assert data["tags"] == ["a", "b"]
    assert data["outline"] == []
    # 模型偶尔把列表写成一整串：按分隔符拆开，总比整条丢掉强
    assert data["questions"] == ["不是列表"]
