# -*- coding: utf-8 -*-
"""PDF → PPT：转出来的文字得是能改的文本框，不能是整页图片。"""
from pathlib import Path

import pymupdf
import pytest
from pptx import Presentation

from app.services import convert


def _digital_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 90), "产品A 技术参数培训要点", fontname="china-s", fontsize=20)
    y = 140
    for line in (
        "一、产品定位：面向办公与研发场景的桌面终端。",
        "二、接口配置：2 个 USB-C、2 个 USB-A、1 个 HDMI。",
        "三、注意：整机功耗 45W，需使用原装电源适配器。",
        "四、推广节奏：华东区域 14 家渠道商，季度覆盖 3 轮。",
    ):
        page.insert_text((60, y), line, fontname="china-s", fontsize=11)
        y += 22
    doc.save(str(path))
    doc.close()
    return path


def _scanned_pdf(path: Path, source: Path) -> Path:
    """把有文字层的那页渲染成图再贴进新 PDF，模拟扫描件。"""
    doc = pymupdf.open(str(source))
    pix = doc[0].get_pixmap(dpi=150)
    doc.close()
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    doc.save(str(path))
    doc.close()
    return path


def test_target_registered():
    assert "pptx" in convert.TARGETS
    assert "pptx" in convert.targets_for("报告.pdf")
    assert "pptx" not in convert.targets_for("报告.docx")  # 只有 PDF 能转 PPT


def test_pdf_to_pptx_keeps_editable_text(tmp_path):
    src = _digital_pdf(tmp_path / "宣传单页.pdf")
    outs = convert.convert_one(src, "pptx", tmp_path, stem="宣传单页")

    assert len(outs) == 1
    out = outs[0]
    assert out.suffix == ".pptx" and out.stat().st_size > 5000

    prs = Presentation(str(out))
    assert len(prs.slides) == 1
    slide = prs.slides[0]
    text_shapes = [s for s in slide.shapes if s.has_text_frame and s.text_frame.text.strip()]
    pics = [s for s in slide.shapes if s.shape_type == 13]

    assert text_shapes, "转出来没有文本框"
    assert not pics, "不该再把整页贴成图片"
    joined = "".join(s.text_frame.text for s in text_shapes)
    assert "产品A" in joined
    assert "接口配置" in joined
    assert "\ufffd" not in joined

    # 中文字体要显式写东亚字体，否则换台机器会掉字
    run = text_shapes[0].text_frame.paragraphs[0].runs[0]
    assert run.font.name
    assert b"a:ea" in run._r.xml.encode("utf-8")


def test_scanned_pdf_to_pptx_uses_ocr(tmp_path):
    src = _scanned_pdf(tmp_path / "扫描件.pdf", _digital_pdf(tmp_path / "底稿.pdf"))
    outs = convert.convert_one(src, "pptx", tmp_path, stem="扫描件")
    prs = Presentation(str(outs[0]))
    slides = list(prs.slides)
    assert len(slides) == 1
    text = "".join(
        s.text_frame.text for s in slides[0].shapes if s.has_text_frame
    )
    # 认字会有小误差，按"认出足够多的字"验收，不抠具体字
    assert len(text.strip()) > 30
    assert "产品" in text


def test_refuses_encrypted_pdf(tmp_path):
    src = _digital_pdf(tmp_path / "加密.pdf")
    doc = pymupdf.open(str(src))
    locked = tmp_path / "加密锁定.pdf"
    doc.save(str(locked), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="123", owner_pw="123")
    doc.close()
    with pytest.raises(convert.ConvertError):
        convert.convert_one(locked, "pptx", tmp_path, stem="加密锁定")


def test_refuses_pptx_with_only_images(tmp_path):
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    img = tmp_path / "blank.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), 0).save(str(img))
    slide.shapes.add_picture(str(img), Inches(0), Inches(0), Inches(1), Inches(1))
    path = tmp_path / "只有图.pptx"
    prs.save(str(path))

    with pytest.raises(convert.ConvertError):
        convert._assert_pptx(path)
