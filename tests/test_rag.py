from app.services.llm import DISCLAIMER, mock_stream
from app.services.rag import SYSTEM_PROMPT, build_messages, sources_payload
from app.services.retrieval import RetrievedChunk


def _src(name="示例必利.md", text="一日3次，每次5mg。"):
    return RetrievedChunk(
        chunk_id=1, document_id=1, document_name=name, text=text, score=0.9
    )


def test_build_messages_contains_refs_and_rules():
    msgs = build_messages("怎么吃？", [_src()], history=[])
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == SYSTEM_PROMPT
    assert "[1]" in msgs[-1]["content"]
    assert "示例必利.md" in msgs[-1]["content"]
    assert "怎么吃？" in msgs[-1]["content"]


def test_build_messages_no_sources():
    msgs = build_messages("无关问题", [], history=[])
    assert "（无检索结果）" in msgs[-1]["content"]


def test_sources_payload_numbering():
    payload = sources_payload([_src(), _src(name="示例他定.md")])
    assert [p["index"] for p in payload] == [1, 2]
    assert payload[1]["document_name"] == "示例他定.md"


def test_mock_stream_with_contexts():
    text = "".join(mock_stream(["一日3次，每次5mg。"]))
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