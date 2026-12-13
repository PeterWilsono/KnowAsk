from app.services.llm import DISCLAIMER, mock_stream
from app.services.rag import SYSTEM_PROMPT, build_messages, sources_payload
from app.services.retrieval import RetrievedChunk


def _src(name="产品A技术参数.md", text="整机功耗 45W，待机功耗低于 1W。"):
    return RetrievedChunk(
        chunk_id=1, document_id=1, document_name=name, text=text, score=0.9
    )


def test_build_messages_contains_refs_and_rules():
    msgs = build_messages("功耗多少？", [_src()], history=[])
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == SYSTEM_PROMPT
    assert "[1]" in msgs[-1]["content"]
    assert "产品A技术参数.md" in msgs[-1]["content"]
    assert "功耗多少？" in msgs[-1]["content"]


def test_build_messages_no_sources():
    msgs = build_messages("无关问题", [], history=[])
    assert "（无检索结果）" in msgs[-1]["content"]


def test_sources_payload_numbering():
    payload = sources_payload([_src(), _src(name="产品B技术参数.md")])
    assert [p["index"] for p in payload] == [1, 2]
    assert payload[1]["document_name"] == "产品B技术参数.md"


def test_mock_stream_with_contexts():
    text = "".join(mock_stream(["整机功耗 45W，待机功耗低于 1W。"]))
    assert "[1]" in text
    assert DISCLAIMER in text
    assert "演示模式" in text


def test_mock_stream_empty():
    text = "".join(mock_stream([]))
    assert "没有找到相关内容" in text


def test_system_prompt_requires_citation_and_honesty():
    assert "[n]" in SYSTEM_PROMPT
    # 资料里没写的要明说；允许推的必须单独标成"分析，原文未提及"
    assert "原文未提及" in SYSTEM_PROMPT
    assert "以下是分析" in SYSTEM_PROMPT
    assert "不许编" in SYSTEM_PROMPT
    # 结构化要求：小标题、表格
    assert "###" in SYSTEM_PROMPT and "表格" in SYSTEM_PROMPT