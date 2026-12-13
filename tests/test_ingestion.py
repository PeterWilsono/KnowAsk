import io

import pytest
from docx import Document as DocxDocument

from app.services.ingestion import parse_file


def test_parse_txt_utf8():
    assert parse_file("a.txt", "示例必利".encode("utf-8")) == "示例必利"


def test_parse_txt_gb18030():
    assert parse_file("a.txt", "示例通窍颗粒".encode("gb18030")) == "示例通窍颗粒"


def test_parse_md():
    assert "# 标题" in parse_file("a.md", "# 标题\n内容".encode("utf-8"))


def test_parse_docx_with_table():
    doc = DocxDocument()
    doc.add_paragraph("示例他定口崩片")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "规格"
    table.rows[0].cells[1].text = "10mg"
    buf = io.BytesIO()
    doc.save(buf)
    text = parse_file("a.docx", buf.getvalue())
    assert "示例他定口崩片" in text
    assert "规格 | 10mg" in text


def test_unsupported_ext():
    with pytest.raises(ValueError):
        parse_file("a.exe", b"xx")


def test_no_ext():
    with pytest.raises(ValueError):
        parse_file("README", b"xx")