"""Writes a described file the way Google answers for it, or as a real Office file.

This file must not import drivenorm either: a mistake it shared with the tool's readers
would hide itself.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

import docx
import openpyxl
import pptx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from openpyxl.styles import Font
from pptx.dml.color import RGBColor as SlideColor
from pptx.util import Inches

from benchmark.corpus import File, Paragraph

GOOGLE = "application/vnd.google-apps."
OFFICE = "application/vnd.openxmlformats-officedocument."
MIME = {
    "Google Doc": GOOGLE + "document",
    "Google Sheet": GOOGLE + "spreadsheet",
    "Google Slides": GOOGLE + "presentation",
    "Word": OFFICE + "wordprocessingml.document",
    "Excel": OFFICE + "spreadsheetml.sheet",
    "PowerPoint": OFFICE + "presentationml.presentation",
}


def render(f: File) -> Any:
    return {
        "Google Doc": google_doc, "Google Sheet": google_sheet, "Google Slides": google_slides,
        "Word": word, "Excel": excel, "PowerPoint": powerpoint,
    }[f.format](f)  # fmt: skip


def _rgb(color: str) -> dict[str, float]:
    channels = zip(("red", "green", "blue"), bytes.fromhex(color[1:]), strict=True)
    return {name: value / 255 for name, value in channels if value}


def google_doc(f: File) -> Any:
    content, lists = [], {}
    glyphs = {level: glyph for p in f.paragraphs if p.bullet for level, glyph in [p.bullet]}
    if glyphs:
        levels = [{"glyphSymbol": glyphs.get(n, glyphs[max(glyphs)])} for n in range(1, 10)]
        lists["list"] = {"listProperties": {"nestingLevels": levels}}
    for p in f.paragraphs:
        style: dict[str, Any] = {
            "weightedFontFamily": {"fontFamily": p.font, "weight": 400},
            "fontSize": {"magnitude": p.size, "unit": "PT"},
        }
        if p.color:
            style["foregroundColor"] = {"color": {"rgbColor": _rgb(p.color)}}
        paragraph: dict[str, Any] = {
            "elements": [{"textRun": {"content": p.text + "\n", "textStyle": style}}],
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT", "lineSpacing": f.spacing * 100},
        }
        if p.bullet:
            paragraph["bullet"] = {"listId": "list", "nestingLevel": p.bullet[0] - 1}
            if p.bullet[0] == 1:
                del paragraph["bullet"]["nestingLevel"]  # Google leaves out a zero
        content.append({"paragraph": paragraph})
    # Google always says what normal text looks like, color included.
    black = {"foregroundColor": {"color": {"rgbColor": {}}}}
    normal = {"namedStyleType": "NORMAL_TEXT", "textStyle": black}
    tab = {"body": {"content": content}, "lists": lists, "namedStyles": {"styles": [normal]}}
    return {"tabs": [{"tabProperties": {"title": "Tab 1"}, "documentTab": tab}]}


def _rows(f: File) -> list[tuple[str, float | None, Paragraph]]:
    """(text, number, look) of each row."""
    numbers = [None if not f.numbers else float(n * 7 - 20) for n in range(len(f.paragraphs))]
    return [(p.text, n, p) for p, n in zip(f.paragraphs, numbers, strict=True)]


def google_sheet(f: File) -> Any:
    def cell(text: str, p: Paragraph, value: dict[str, Any]) -> dict[str, Any]:
        look: dict[str, Any] = {"fontFamily": p.font, "fontSize": p.size}
        look["foregroundColorStyle"] = {"rgbColor": _rgb(p.color) if p.color else {}}
        shown = {"formattedValue": text, "effectiveValue": value}
        return {**shown, "effectiveFormat": {"textFormat": look}}

    rows = []
    for n, (text, number, p) in enumerate(_rows(f)):
        cells = [cell(text, p, {"stringValue": text})]
        if f.error and n == 1:
            cells.append(cell("#REF!", p, {"errorValue": {"type": "REF"}}))
        elif number is not None:
            cells.append(cell(f"{number:g}", p, {"numberValue": number}))
        rows.append({"values": cells})
    size = {"rowCount": len(rows), "columnCount": 2 if f.numbers or f.error else 1}
    props = {"title": "Sheet1", "sheetType": "GRID", "gridProperties": size}
    data = {"rowData": rows, "rowMetadata": [{"pixelSize": f.spacing}] * len(rows)}
    return {"sheets": [{"properties": props}]}, {"Sheet1": data}


def google_slides(f: File) -> Any:
    slides = []
    for start in range(0, len(f.paragraphs), 6):
        elements: list[dict[str, Any]] = []
        for p in f.paragraphs[start : start + 6]:
            style: dict[str, Any] = {"fontFamily": p.font}
            if p.color:
                style["foregroundColor"] = {"opaqueColor": {"rgbColor": _rgb(p.color)}}
            marker = {}
            if p.bullet:
                marker = {"bullet": {"nestingLevel": p.bullet[0] - 1, "glyph": p.bullet[1]}}
            elements.append({"paragraphMarker": marker})
            elements.append({"textRun": {"content": p.text + "\n", "style": style}})
        shape = {"shapeType": "TEXT_BOX", "text": {"textElements": elements}}
        slides.append({"pageElements": [{"objectId": f"s{start}", "shape": shape}]})
    return {"slides": slides, "layouts": [], "masters": []}


def word(f: File) -> bytes:
    d = docx.Document()
    numbers = {}
    for p in f.paragraphs:
        paragraph = d.add_paragraph()
        paragraph.paragraph_format.line_spacing = f.spacing
        run = paragraph.add_run(p.text)
        run.font.name, run.font.size = p.font, Pt(p.size)
        if p.color:
            run.font.color.rgb = RGBColor.from_string(p.color[1:].upper())
        if p.bullet:
            if p.bullet not in numbers:
                numbers[p.bullet] = _word_list(d, *p.bullet)
            props = paragraph._p.get_or_add_pPr().get_or_add_numPr()
            props.get_or_add_ilvl().val = p.bullet[0] - 1
            props.get_or_add_numId().val = numbers[p.bullet]
    return _saved(d)


def _word_list(d: Any, level: int, glyph: str) -> int:
    numbering = d.part.numbering_part.element
    abstract = OxmlElement("w:abstractNum")
    number = 900 + len(numbering)
    abstract.set(qn("w:abstractNumId"), str(number))
    lvl = OxmlElement("w:lvl")
    lvl.set(qn("w:ilvl"), str(level - 1))
    for tag, value in (("w:numFmt", "bullet"), ("w:lvlText", glyph)):
        child = OxmlElement(tag)
        child.set(qn("w:val"), value)
        lvl.append(child)
    abstract.append(lvl)
    numbering.insert(0, abstract)
    return int(numbering.add_num(number).numId)


def excel(f: File) -> bytes:
    book = openpyxl.Workbook()
    tab = book.active
    for n, (text, number, p) in enumerate(_rows(f), 1):
        tab.cell(n, 1, text)
        if f.error and n == 2:
            tab.cell(n, 2, "#REF!").data_type = "e"
        elif number is not None:
            tab.cell(n, 2, number)
        for cell in tab[n]:
            color = "FF" + p.color[1:].upper() if p.color else None
            cell.font = Font(name=p.font, size=p.size, color=color)
        tab.row_dimensions[n].height = f.spacing * 0.75
    return _saved(book)


def powerpoint(f: File) -> bytes:
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    frame = slide.shapes.add_textbox(0, 0, Inches(8), Inches(6)).text_frame
    for n, p in enumerate(f.paragraphs):
        paragraph = frame.paragraphs[0] if n == 0 else frame.add_paragraph()
        run = paragraph.add_run()
        run.text, run.font.name = p.text, p.font
        if p.color:
            run.font.color.rgb = SlideColor.from_string(p.color[1:].upper())
        if p.bullet:
            paragraph.level = p.bullet[0] - 1
            mark = paragraph._p.get_or_add_pPr().makeelement(
                "{http://schemas.openxmlformats.org/drawingml/2006/main}buChar",
                {"char": p.bullet[1]},
            )
            paragraph._p.pPr.append(mark)
    return _saved(deck)


def _saved(document: Any) -> bytes:
    out = BytesIO()
    document.save(out)
    return out.getvalue()
