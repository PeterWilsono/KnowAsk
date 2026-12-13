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
    slide.shapes.title.text = "产品A 技术参数"
    slide.placeholders[1].text = "接口：2 个 USB-C、2 个 USB-A\n功耗：整机 45W"

    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = "性能数据"
    rows, cols = 2, 2
    table = slide2.shapes.add_table(rows, cols, Inches(1), Inches(2), Inches(6), Inches(1)).table
    table.cell(0, 0).text = "指标"
    table.cell(0, 1).text = "数值"
    table.cell(1, 0).text = "功耗"
    table.cell(1, 1).text = "45W"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "主要参数"
    ws.append(["项目", "数值", "备注"])
    ws.append(["功耗", "45W", "整机"])
    ws.append(["内存", "16GB", "—"])
    ws2 = wb.create_sheet("售后")
    ws2.append(["项目", "说明"])
    ws2.append(["保修", "整机 2 年"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_pptx_keeps_slides_as_sections():
    text = parse_file("产品A介绍.pptx", _pptx_bytes())
    assert "## 第 1 页 · 产品A 技术参数" in text
    assert "## 第 2 页 · 性能数据" in text
    assert "整机 45W" in text
    # 表格必须带表头，且表头与数值不分离
    assert "| 指标 | 数值 |" in text
    assert "| 功耗 | 45W |" in text


def test_parse_path_pptx_fast_reads_same_sections(tmp_path):
    """大 PPT 走 zip 快路径，页码/标题/正文/表格都要和 python-pptx 版一致。"""
    from app.services.ingestion import parse_path

    p = tmp_path / "大文件.pptx"
    p.write_bytes(_pptx_bytes())
    text = parse_path("大文件.pptx", p, fast_pptx_bytes=1)  # 阈值压到 1 字节，强制走快路径
    assert "## 第 1 页 · 产品A 技术参数" in text
    assert "## 第 2 页 · 性能数据" in text
    assert "接口：2 个 USB-C、2 个 USB-A" in text
    assert "功耗：整机 45W" in text
    assert "| 指标 | 数值 |" in text
    assert "| 功耗 | 45W |" in text
    # 标题不应该在正文里再出现一遍
    assert text.count("产品A 技术参数") == 1


def test_parse_path_pptx_small_files_stay_on_pptx_route(tmp_path):
    from app.services.ingestion import parse_path

    p = tmp_path / "小文件.pptx"
    p.write_bytes(_pptx_bytes())
    text = parse_path("小文件.pptx", p)  # 默认阈值 12MB，小文件仍走 python-pptx
    assert "## 第 1 页 · 产品A 技术参数" in text
    assert "整机 45W" in text


def test_parse_path_rejects_unknown_ext(tmp_path):
    from app.services.ingestion import parse_path

    p = tmp_path / "x.xyz"
    p.write_bytes(b"hello")
    with pytest.raises(ValueError):
        parse_path("x.xyz", p)


def test_parse_xlsx_keeps_sheets_and_headers():
    text = parse_file("产品A资料.xlsx", _xlsx_bytes())
    assert "## 主要参数" in text
    assert "## 售后" in text
    assert "| 项目 | 数值 | 备注 |" in text
    assert "| 功耗 | 45W | 整机 |" in text


def test_parse_csv_gbk():
    raw = "产品,功耗\n产品A,45W\n".encode("gb18030")
    text = parse_file("清单.csv", raw)
    assert "| 产品 | 功耗 |" in text
    assert "| 产品A | 45W |" in text


def test_parse_markdown_ok():
    text = parse_file("说明.md", "## 功耗\n整机 45W。".encode("utf-8"))
    assert "整机 45W" in text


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
