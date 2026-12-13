import io

import pytest
from docx import Document as DocxDocument

from app.services.ingestion import parse_file


def test_parse_txt_utf8():
    assert parse_file("a.txt", "产品A技术参数".encode("utf-8")) == "产品A技术参数"


def test_parse_txt_gb18030():
    assert parse_file("a.txt", "项目验收规范".encode("gb18030")) == "项目验收规范"


def test_parse_md():
    assert "# 标题" in parse_file("a.md", "# 标题\n内容".encode("utf-8"))


def test_parse_docx_with_table():
    doc = DocxDocument()
    doc.add_paragraph("产品B技术参数")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "功耗"
    table.rows[0].cells[1].text = "90W"
    buf = io.BytesIO()
    doc.save(buf)
    text = parse_file("a.docx", buf.getvalue())
    assert "产品B技术参数" in text
    assert "功耗 | 90W" in text


def test_unsupported_ext():
    with pytest.raises(ValueError):
        parse_file("a.exe", b"xx")


def test_no_ext():
    with pytest.raises(ValueError):
        parse_file("README", b"xx")