"""多格式解析：PPT / Excel / CSV / 老格式提示。

测试用的 pptx、xlsx 都是运行时用对应库现场生成的——不往仓库塞二进制样本，
也顺便保证了「解析器能读标准输出」这件事。
"""
import io

import pytest

from app.services.ingestion import parse_file


def _pptx_bytes() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "示例必利 产品介绍"
    slide.placeholders[1].text = "适应症：功能性消化不良\n用法：一次 5mg，一日三次"

    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = "安全性数据"
    rows, cols = 2, 2
    table = slide2.shapes.add_table(rows, cols, Inches(1), Inches(2), Inches(6), Inches(1)).table
    table.cell(0, 0).text = "不良反应"
    table.cell(0, 1).text = "发生率"
    table.cell(1, 0).text = "腹泻"
    table.cell(1, 1).text = "1.8%"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "用法用量"
    ws.append(["人群", "剂量", "频次"])
    ws.append(["成人", "5mg", "一日三次"])
    ws.append(["儿童", "遵医嘱", "—"])
    ws2 = wb.create_sheet("禁忌")
    ws2.append(["项目", "说明"])
    ws2.append(["禁忌", "对本品过敏者禁用"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_pptx_keeps_slides_as_sections():
    text = parse_file("示例必利介绍.pptx", _pptx_bytes())
    assert "## 第 1 页 · 示例必利 产品介绍" in text
    assert "## 第 2 页 · 安全性数据" in text
    assert "一次 5mg，一日三次" in text
    # 表格必须带表头，且表头与数值不分离
    assert "| 不良反应 | 发生率 |" in text
    assert "| 腹泻 | 1.8% |" in text


def test_parse_path_pptx_fast_reads_same_sections(tmp_path):
    """大 PPT 走 zip 快路径，页码/标题/正文/表格都要和 python-pptx 版一致。"""
    from app.services.ingestion import parse_path

    p = tmp_path / "大文件.pptx"
    p.write_bytes(_pptx_bytes())
    text = parse_path("大文件.pptx", p, fast_pptx_bytes=1)  # 阈值压到 1 字节，强制走快路径
    assert "## 第 1 页 · 示例必利 产品介绍" in text
    assert "## 第 2 页 · 安全性数据" in text
    assert "适应症：功能性消化不良" in text
    assert "用法：一次 5mg，一日三次" in text
    assert "| 不良反应 | 发生率 |" in text
    assert "| 腹泻 | 1.8% |" in text
    # 标题不应该在正文里再出现一遍
    assert text.count("示例必利 产品介绍") == 1


def test_parse_path_pptx_small_files_stay_on_pptx_route(tmp_path):
    from app.services.ingestion import parse_path

    p = tmp_path / "小文件.pptx"
    p.write_bytes(_pptx_bytes())
    text = parse_path("小文件.pptx", p)  # 默认阈值 12MB，小文件仍走 python-pptx
    assert "## 第 1 页 · 示例必利 产品介绍" in text
    assert "一次 5mg，一日三次" in text


def test_parse_path_rejects_unknown_ext(tmp_path):
    from app.services.ingestion import parse_path

    p = tmp_path / "x.xyz"
    p.write_bytes(b"hello")
    with pytest.raises(ValueError):
        parse_path("x.xyz", p)


def test_parse_xlsx_keeps_sheets_and_headers():
    text = parse_file("示例必利资料.xlsx", _xlsx_bytes())
    assert "## 用法用量" in text
    assert "## 禁忌" in text
    assert "| 人群 | 剂量 | 频次 |" in text
    assert "| 成人 | 5mg | 一日三次 |" in text


def test_parse_csv_gbk():
    raw = "药品,规格\n示例必利,5mg\n".encode("gb18030")
    text = parse_file("清单.csv", raw)
    assert "| 药品 | 规格 |" in text
    assert "| 示例必利 | 5mg |" in text


def test_parse_markdown_ok():
    text = parse_file("说明.md", "## 用法用量\n一次 5mg。".encode("utf-8"))
    assert "一次 5mg" in text


@pytest.mark.parametrize("name", ["旧版.doc", "旧版.ppt", "旧版.xls"])
def test_legacy_office_formats_get_actionable_hint(name):
    with pytest.raises(ValueError) as exc:
        parse_file(name, b"xx")
    assert "另存为" in str(exc.value)


def test_unsupported_extension_lists_supported():
    with pytest.raises(ValueError) as exc:
        parse_file("x.rar", b"xx")
    assert "pptx" in str(exc.value) and "xlsx" in str(exc.value)


def test_long_table_is_split_with_repeated_header():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "大表"
    ws.append(["编号", "内容"])
    for i in range(40):
        ws.append([i, f"第{i}行数据"])
    buf = io.BytesIO()
    wb.save(buf)
    text = parse_file("大表.xlsx", buf.getvalue())
    # 40 行应被分成 3 片，每片都重新带表头
    assert text.count("| 编号 | 内容 |") == 3
    assert "表头续" in text
