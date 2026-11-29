from __future__ import annotations

import re
from pathlib import Path

from .config import PDFConfig


def _plain(line: str) -> str:
    line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
    line = re.sub(r"[*_`#>]", "", line)
    return re.sub(r"^\s*\d+\.\s*", "", line).strip()


def generate_pdf(markdown: str, output: Path, config: PDFConfig) -> Path:
    if not config.enabled:
        raise RuntimeError("PDF output is disabled")
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    except ImportError as exc:
        raise RuntimeError(
            "install the PDF extra: pip install 'wechat-public-account-content[pdf]'"
        ) from exc
    if not config.font_regular or not config.font_regular.is_file():
        raise RuntimeError("pdf.font_regular must point to an existing CJK font")
    pdfmetrics.registerFont(TTFont("DigestRegular", str(config.font_regular)))
    if config.font_bold and config.font_bold.is_file():
        pdfmetrics.registerFont(TTFont("DigestBold", str(config.font_bold)))
    else:
        pdfmetrics.registerFont(TTFont("DigestBold", str(config.font_regular)))

    output.parent.mkdir(parents=True, exist_ok=True)
    styles = getSampleStyleSheet()
    body = ParagraphStyle(
        "DigestBody",
        parent=styles["BodyText"],
        fontName="DigestRegular",
        fontSize=9.5,
        leading=15,
        spaceAfter=5,
    )
    heading = ParagraphStyle(
        "DigestHeading",
        parent=body,
        fontName="DigestBold",
        fontSize=13,
        leading=18,
        spaceBefore=8,
        spaceAfter=6,
    )
    title_style = ParagraphStyle(
        "DigestTitle",
        parent=heading,
        fontSize=18,
        leading=24,
        alignment=1,
        spaceAfter=12,
    )
    story = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if not line or line == "---":
            story.append(Spacer(1, 3))
            continue
        if line.startswith("# "):
            story.append(Paragraph(_plain(line[2:]), title_style))
        elif line.startswith("## "):
            story.append(Paragraph(_plain(line[3:]), heading))
        elif line.startswith("- "):
            story.append(Paragraph("• " + _plain(line[2:]), body))
        else:
            story.append(Paragraph(_plain(line), body))
    doc = SimpleDocTemplate(
        str(output),
        pagesize=A4,
        rightMargin=22 * mm,
        leftMargin=22 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        title=output.stem,
    )
    doc.build(story)
    return output
