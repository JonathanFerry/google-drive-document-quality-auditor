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
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font, PatternFill
from pptx.dml.color import RGBColor as SlideColor
from pptx.util import Inches

from benchmark.corpus import File, Paragraph

DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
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
    if _more(f, "raw"):  # new_rules.py writes its files itself
        return f.raw
    return {
        "Google Doc": google_doc, "Google Sheet": google_sheet, "Google Slides": google_slides,
        "Word": word, "Excel": excel, "PowerPoint": powerpoint,
    }[f.format](f)  # fmt: skip


def _more(thing: Any, what: str) -> Any:
    """Something that only the Drives of rules_corpus.py have."""
    return getattr(thing, what, None)


def _rgb(color: str) -> dict[str, float]:
    channels = zip(("red", "green", "blue"), bytes.fromhex(color[1:]), strict=True)
    return {name: value / 255 for name, value in channels if value}


def google_doc(f: File) -> Any:
    content, lists = [], {}
    glyphs = {level: glyph for p in f.paragraphs if p.bullet for level, glyph in [p.bullet]}
    if glyphs:
        levels = [{"glyphSymbol": glyphs.get(n, glyphs[max(glyphs)])} for n in range(1, 10)]
        lists["list"] = {"listProperties": {"nestingLevels": levels}}
    for n, p in enumerate(f.paragraphs):
        style: dict[str, Any] = {
            "weightedFontFamily": {"fontFamily": p.font, "weight": 400},
            "fontSize": {"magnitude": p.size, "unit": "PT"},
        }
        if p.color or _more(p, "link"):
            style["foregroundColor"] = {"color": {"rgbColor": _rgb(p.color or _more(p, "link"))}}
        if _more(p, "link"):
            style["link"] = {"url": "https://example.test/"}
        if _more(p, "highlight"):
            style["backgroundColor"] = {"color": {"rgbColor": _rgb(_more(p, "highlight"))}}
        paragraph: dict[str, Any] = {
            "elements": [{"textRun": {"content": p.text + "\n", "textStyle": style}}],
            "paragraphStyle": {
                "namedStyleType": "HEADING_1" if _more(p, "heading") else "NORMAL_TEXT",
                "lineSpacing": (_more(p, "spacing") or f.spacing) * 100,
            },
        }
        if p.bullet:
            paragraph["bullet"] = {"listId": "list", "nestingLevel": p.bullet[0] - 1}
            if _more(f, "has") is not None:  # these can have two bullets for one level
                paragraph["bullet"]["listId"] = f"list {n}"
                levels = [{"glyphSymbol": p.bullet[1]}]
                lists[f"list {n}"] = {"listProperties": {"nestingLevels": levels}}
            if p.bullet[0] == 1:
                del paragraph["bullet"]["nestingLevel"]  # Google leaves out a zero
        content.append({"paragraph": paragraph})
    # Google always says what normal text looks like, color included.
    black = {"foregroundColor": {"color": {"rgbColor": {}}}}
    normal = {"namedStyleType": "NORMAL_TEXT", "textStyle": black}
    tab = {"body": {"content": content}, "lists": lists, "namedStyles": {"styles": [normal]}}
    return {"tabs": [{"tabProperties": {"title": _more(f, "tab") or "Tab 1"}, "documentTab": tab}]}


def _rows(f: File) -> list[tuple[str, float | None, Paragraph]]:
    """(text, number, look) of each row."""
    numbers = [None if not f.numbers else float(n * 7 - 20) for n in range(len(f.paragraphs))]
    return [(p.text, n, p) for p, n in zip(f.paragraphs, numbers, strict=True)]


def google_sheet(f: File) -> Any:
    def cell(text: str, p: Paragraph, value: dict[str, Any]) -> dict[str, Any]:
        look: dict[str, Any] = {"fontFamily": p.font, "fontSize": p.size}
        look["foregroundColorStyle"] = {"rgbColor": _rgb(p.color) if p.color else {}}
        shown = {"formattedValue": text, "effectiveValue": value}
        form: dict[str, Any] = {"textFormat": look}
        if _more(p, "fill"):
            form["backgroundColorStyle"] = {"rgbColor": _rgb(_more(p, "fill"))}
        return {**shown, "effectiveFormat": form}

    # Empty cells have a font too. Where no rule is about it, any will do.
    empty = _more(f, "empty_fonts") or []
    blank = {"effectiveFormat": {"textFormat": {"fontFamily": [*empty, "Arial"][0]}}}
    rows: list[dict[str, Any]] = []
    for n, (text, number, p) in enumerate(_rows(f)):
        cells = [cell(text, p, {"stringValue": text})]
        if f.error and n == 1:
            cells.append(cell("#REF!", p, {"errorValue": {"type": "REF"}}))
        elif number is not None:
            cells.append(cell(f"{number:g}", p, {"numberValue": number}))
        for text in _side(f, n):
            value = {"errorValue": {"type": "REF"}} if text[:1] == "#" else {"stringValue": text}
            cells.append(cell(text, p, value) if text else blank)
        if n == 0 and _more(f, "note"):
            cells[0]["note"] = f.note
        rows.append({"values": cells})
    for font in empty:  # above the last row, so that they do not count as unused
        rows.insert(1, {"values": [{"effectiveFormat": {"textFormat": {"fontFamily": font}}}]})
    width = max(len(r["values"]) for r in rows)
    size = {"rowCount": len(rows), "columnCount": 2 if f.numbers or f.error else 1}
    if _more(f, "has") is not None:
        size = {"rowCount": len(rows) + f.spare_rows, "columnCount": width + f.spare_columns}
    props = {"title": "Sheet1", "sheetType": "GRID", "gridProperties": size}
    data = {
        "rowData": rows,
        "rowMetadata": [
            {"pixelSize": int(_more(p, "spacing") or f.spacing)}
            for p in [*f.paragraphs, *f.paragraphs[:1] * len(empty)]
        ],
    }
    sheet: dict[str, Any] = {"properties": props}
    if _more(f, "conditional"):
        sheet["conditionalFormats"] = [
            {"booleanRule": {"format": {"backgroundColorStyle": {"rgbColor": _rgb(c)}}}}
            for c in f.conditional
        ]
    return {"sheets": [sheet]}, {"Sheet1": data}


def _side(f: File, row: int) -> list[str]:
    """What is in the columns next to the text: yes or no, then an error."""
    answers, errors = _more(f, "answers") or [], _more(f, "errors") or []
    if not (answers or errors):
        return []
    answer = "Done?" if answers and row == 0 else [*answers, *[""] * 99][row - 1] if row else ""
    found = [answer, errors[row] if row < len(errors) else ""]
    while found and not found[-1]:
        found.pop()
    return found


def google_slides(f: File) -> Any:
    slides = []
    for start in range(0, len(f.paragraphs), 6):
        elements: list[dict[str, Any]] = []
        for p in f.paragraphs[start : start + 6]:
            style: dict[str, Any] = {"fontFamily": p.font}
            if p.color:
                style["foregroundColor"] = {"opaqueColor": {"rgbColor": _rgb(p.color)}}
            if _more(p, "link"):
                style["foregroundColor"] = {"opaqueColor": {"rgbColor": _rgb(_more(p, "link"))}}
                style["link"] = {"url": "https://example.test/"}
            if _more(p, "highlight"):
                color = {"rgbColor": _rgb(_more(p, "highlight"))}
                style["backgroundColor"] = {"opaqueColor": color}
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
        if _more(p, "heading"):
            paragraph.style = "Heading 1"
        paragraph.paragraph_format.line_spacing = _more(p, "spacing") or f.spacing
        run = paragraph.add_run(p.text)
        run.font.name, run.font.size = p.font, Pt(p.size)
        if p.color:
            run.font.color.rgb = RGBColor.from_string(p.color[1:].upper())
        if _more(p, "highlight"):  # Word's own list has other colors, shading has them all
            shade = OxmlElement("w:shd")
            shade.set(qn("w:val"), "clear")
            shade.set(qn("w:fill"), _more(p, "highlight")[1:].upper())
            run._r.get_or_add_rPr().append(shade)
        if _more(p, "link"):
            run.font.color.rgb = RGBColor.from_string(p.link[1:].upper())
            link = OxmlElement("w:hyperlink")
            link.set(qn("w:anchor"), "place")
            run._r.addprevious(link)
            link.append(run._r)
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
        for cell in tab[n][: 1 if number is None and not f.error else 2]:
            color = "FF" + p.color[1:].upper() if p.color else None
            cell.font = Font(name=p.font, size=p.size, color=color)
            if _more(p, "fill"):
                cell.fill = PatternFill("solid", fgColor=p.fill[1:].upper())
        for column, text in enumerate(_side(f, n - 1), 2 + (number is not None)):
            if text:
                side = tab.cell(n, column, text)
                side.font = Font(name=p.font, size=p.size)
                side.data_type = "e" if text[0] == "#" else "s"
        if n <= len(_more(f, "empty_fonts") or []):
            tab.cell(n, 9).font = Font(name=f.empty_fonts[n - 1])
        tab.row_dimensions[n].height = (_more(p, "spacing") or f.spacing) * 0.75
    if _more(f, "note"):
        tab["A1"].comment = Comment(f.note, "Someone")
    for color in _more(f, "conditional") or []:
        fill = PatternFill("solid", bgColor=color[1:].upper())
        tab.conditional_formatting.add("A1:A3", CellIsRule("equal", ["1"], fill=fill))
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
        if _more(p, "link"):
            run.hyperlink.address = "https://example.test/"
            run.font.color.rgb = SlideColor.from_string(p.link[1:].upper())
        if _more(p, "highlight"):
            props = run._r.get_or_add_rPr()
            mark = props.makeelement(f"{DRAWING}highlight", {})
            mark.append(mark.makeelement(f"{DRAWING}srgbClr", {"val": p.highlight[1:].upper()}))
            props.insert(1 if p.color or _more(p, "link") else 0, mark)
        if p.bullet:
            paragraph.level = p.bullet[0] - 1
            mark = paragraph._p.get_or_add_pPr().makeelement(
                f"{DRAWING}buChar",
                {"char": p.bullet[1]},
            )
            paragraph._p.pPr.append(mark)
    return _saved(deck)


def _saved(document: Any) -> bytes:
    out = BytesIO()
    document.save(out)
    return out.getvalue()
