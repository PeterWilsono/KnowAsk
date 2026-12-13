import io

from tests.conftest import parse_sse


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["llm_mode"] == "mock"


def test_static_index(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "KnowAsk" in r.text


def test_seed_and_list(client):
    r = client.post("/api/documents/seed")
    assert r.status_code == 200
    # 5 份：3 份主文档 + 2 份易混淆的干扰文档（示例立酮 / 示例雷定）
    assert len(r.json()["loaded"]) == 5
    # 幂等：重复载入不新增
    r2 = client.post("/api/documents/seed")
    assert r2.json()["loaded"] == []
    docs = client.get("/api/documents").json()
    assert len(docs) == 5
    assert all(d["chunk_count"] > 0 for d in docs)


def test_upload_and_delete(client):
    r = client.post(
        "/api/documents",
        files={"file": ("测试药.txt", io.BytesIO("测试药用于测试症状。".encode("utf-8")))},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok_count"] == 1
    doc_id = body["items"][0]["id"]
    assert client.delete(f"/api/documents/{doc_id}").status_code == 200
    assert client.delete(f"/api/documents/{doc_id}").status_code == 404


def test_upload_multiple_files(client):
    r = client.post(
        "/api/documents",
        files=[
            ("files", ("甲药.txt", io.BytesIO("甲药用于甲症状。".encode("utf-8")))),
            ("files", ("乙药.txt", io.BytesIO("乙药用于乙症状。".encode("utf-8")))),
            ("files", ("坏文件.exe", io.BytesIO(b"xx"))),
        ],
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok_count"] == 2 and body["fail_count"] == 1
    assert {d["name"] for d in client.get("/api/documents").json()} >= {"甲药.txt", "乙药.txt"}


def test_upload_replaces_same_name(client):
    for _ in range(2):
        client.post(
            "/api/documents",
            files={"file": ("同名药.txt", io.BytesIO("同名药一次一片。".encode("utf-8")))},
        )
    docs = [d for d in client.get("/api/documents").json() if d["name"] == "同名药.txt"]
    assert len(docs) == 1, "同名文件应覆盖旧版本，而不是并存"


def test_upload_bad_type(client):
    r = client.post(
        "/api/documents", files={"file": ("a.exe", io.BytesIO(b"xx"))}
    )
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["ok"] is False and "不支持" in item["error"]


def test_clear_documents(client):
    client.post("/api/documents/seed")
    assert client.delete("/api/documents").json()["deleted"] == 5
    assert client.get("/api/documents").json() == []


def test_formats_endpoint(client):
    body = client.get("/api/documents/formats").json()
    for ext in ("pdf", "docx", "pptx", "xlsx", "csv"):
        assert ext in body["extensions"]
    # 上限必须够传得动 100MB+ 的 PPT，不能再是 20MB
    assert body["max_mb"] >= 200
    assert body["max_files"] >= 20


def test_upload_keeps_original_in_library(client, settings):
    client.post(
        "/api/documents",
        files={"file": ("原件留存.txt", io.BytesIO("原件要留在知识库文件夹里。".encode("utf-8")))},
    )
    assert (settings.library_dir / "未分类" / "原件留存.txt").exists()


def test_upload_over_limit_says_so(settings):
    import dataclasses

    from fastapi.testclient import TestClient

    from app.main import create_app

    tiny = dataclasses.replace(settings, max_upload_mb=0)  # 上限压到 0，任何文件都超
    with TestClient(create_app(tiny)) as c:
        r = c.post("/api/documents", files={"file": ("大文件.txt", io.BytesIO(b"a" * 4000))})
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["ok"] is False and "上限" in item["error"]


def test_upload_big_pptx_goes_fast_path(settings):
    """把快路径阈值压到 0，让普通大小的 PPT 也走 zip 直抽，验证整条 HTTP 链路。"""
    import dataclasses

    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.test_parsers import _pptx_bytes

    tiny = dataclasses.replace(settings, pptx_fast_mb=0)
    with TestClient(create_app(tiny)) as c:
        r = c.post(
            "/api/documents",
            files={
                "files": (
                    "大版本.pptx",
                    io.BytesIO(_pptx_bytes()),
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                )
            },
            data={"category": "产品"},
        )
        body = r.json()
        assert body["ok_count"] == 1, body
        assert body["items"][0]["chunk_count"] > 0
        docs = c.get("/api/documents").json()
        assert any(d["name"] == "大版本.pptx" for d in docs)
    assert (settings.library_dir / "产品" / "大版本.pptx").exists()


def test_short_document_is_fully_visible(client):
    """库里只有一份短资料时，问法与原文没有字面重叠，也要把整份给模型看。

    真实场景：手册写「适用面积 20-40 平方米」，用户问「55 平米够用吗」——
    这两句话一个词都不重合，纯检索排不上「适用面积」那一节，
    模型只能答"没提"，而答案其实就在文件里。
    """
    manual = (
        "# K3 产品手册\n\n## 适用面积\n适用面积 20 到 40 平方米。超过 40 平方米建议两台。\n\n"
        "## 功率与电源\n额定功率 1200W，额定电压 220V。\n\n"
        "## 保修\n整机保修 2 年，滤芯不在保修范围内。\n"
    )
    client.post(
        "/api/documents",
        files={"file": ("K3.md", io.BytesIO(manual.encode("utf-8")), "text/markdown")},
        data={"category": "手册"},
    )
    body = client.post(
        "/api/chat",
        json={"question": "我家客厅 55 平米，一台够用吗", "category": "手册", "stream": False},
    ).text
    events = parse_sse(body)
    src = next((e for e in events if e["type"] == "sources"), None)
    assert src is not None
    assert src["refused"] is False
    sections = [s.get("section", "") for s in src["sources"]]
    assert any("适用面积" in s for s in sections), sections


def test_chat_flow_with_sources(client):
    client.post("/api/documents/seed")
    r = client.post("/api/chat", json={"question": "示例必利的用法用量是什么？"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    types = [e["type"] for e in events]
    assert types[0] == "sources"
    assert "delta" in types and types[-1] == "done"
    sources = events[0]["sources"]
    assert sources and sources[0]["document_name"].endswith(".md")
    answer = "".join(e["text"] for e in events if e["type"] == "delta")
    assert "[1]" in answer
    conv_id = events[-1]["conversation_id"]
    msg_id = events[-1]["message_id"]

    # 会话与历史
    convs = client.get("/api/conversations").json()
    assert convs[0]["id"] == conv_id
    msgs = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["sources"]

    # 追问（复用会话）
    r2 = client.post(
        "/api/chat",
        json={"question": "那不良反应呢？", "conversation_id": conv_id},
    )
    events2 = parse_sse(r2.text)
    assert events2[-1]["conversation_id"] == conv_id
    msgs2 = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert len(msgs2) == 4

    # 反馈
    fb = client.post(f"/api/messages/{msg_id}/feedback", json={"rating": 1})
    assert fb.status_code == 200
    assert fb.json()["rating"] == 1

    # 删除会话
    assert client.delete(f"/api/conversations/{conv_id}").status_code == 200
    assert client.get(f"/api/conversations/{conv_id}/messages").status_code == 404


def test_chat_empty_knowledge_base(client):
    r = client.post("/api/chat", json={"question": "随便问点什么"})
    events = parse_sse(r.text)
    assert events[0]["sources"] == []
    assert events[0]["refused"] is True
    answer = "".join(e["text"] for e in events if e["type"] == "delta")
    assert "知识库" in answer


def test_feedback_validation(client):
    assert client.post("/api/messages/999/feedback", json={"rating": 1}).status_code == 404
    client.post("/api/documents/seed")
    r = client.post("/api/chat", json={"question": "示例通窍颗粒怎么吃？"})
    msg_id = parse_sse(r.text)[-1]["message_id"]
    assert client.post(f"/api/messages/{msg_id}/feedback", json={"rating": 0}).status_code == 400


def test_chat_question_validation(client):
    assert client.post("/api/chat", json={"question": ""}).status_code == 422


def test_access_token(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    settings.access_token = "secret123"
    app = create_app(settings)
    with TestClient(app) as c:
        assert c.get("/api/documents").status_code == 401
        assert c.get(
            "/api/documents", headers={"X-Access-Token": "secret123"}
        ).status_code == 200
        assert c.get("/api/documents?token=secret123").status_code == 200
        # 静态页不需要口令
        assert c.get("/").status_code == 200