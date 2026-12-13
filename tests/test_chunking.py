import pytest

from app.services.chunking import split_text


def test_empty_text():
    assert split_text("") == []
    assert split_text("   \n  ") == []


def test_short_text_single_chunk():
    text = "本品用于急性鼻窦炎。"
    assert split_text(text, 500, 80) == [text]


def test_long_text_multiple_chunks_with_limit():
    text = "\n\n".join(f"第{i}段。" + "药理作用说明内容。" * 20 for i in range(10))
    size, overlap = 200, 40
    chunks = split_text(text, size, overlap)
    assert len(chunks) > 1
    assert all(len(c) <= size + overlap for c in chunks)
    assert all(c.strip() for c in chunks)


def test_single_long_paragraph_hard_split():
    text = "字" * 1200
    chunks = split_text(text, 300, 50)
    assert len(chunks) >= 4
    assert all(len(c) <= 350 for c in chunks)


def test_overlap_must_be_smaller_than_size():
    with pytest.raises(ValueError):
        split_text("内容", 100, 100)


def test_heading_boundary():
    text = "# 标题一\n内容甲\n\n# 标题二\n内容乙"
    chunks = split_text(text, 500, 80)
    assert len(chunks) == 1  # 短文本合并为一块
    assert "标题一" in chunks[0] and "标题二" in chunks[0]