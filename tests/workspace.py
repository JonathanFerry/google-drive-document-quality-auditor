"""A stand-in for Google that carries out edits the way Google documents it.

It is written without the code it tests. Files are kept as letters with a look each, not as
the JSON that Google returns. Positions are worked out anew for every answer, requests are
refused when a position or a version is wrong, and Google's habits that get in the way are
copied: a new text takes over the look before it, a look that equals the paragraph's own
goes away, a change of a whole paragraph also changes its line end.
"""

from __future__ import annotations

import copy
import hashlib
import io
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import docx
import openpyxl
import pptx

from drivenorm import drive
from drivenorm.normalize.proposal import OPERATIONS, Proposal
from drivenorm.normalize.review import exact
from tests import support
from tests.support import DOC, DOCX, SHEET, SLIDES, FakeGoogle, http_error

XLSX = drive.OFFICE + "spreadsheetml.sheet"
PPTX = drive.OFFICE + "presentationml.presentation"


def wide(text):
    """The length in UTF-16 units."""
    return sum(2 if ord(c) > 0xFFFF else 1 for c in text)


def refuse(why):
    raise http_error(400, why)


def color(hexa):
    """As Google writes it: a channel of zero is left out."""
    channels = {n: int(hexa[i : i + 2], 16) / 255
                for n, i in (("red", 1), ("green", 3), ("blue", 5))}  # fmt: skip
    return {"rgbColor": {n: v for n, v in channels.items() if v}}


def look(font=None, size=None, fg=None, bg=None, link=None, bold=False, **more):
    """The look of a piece of a document."""
    style = {}
    if font:
        style["weightedFontFamily"] = {"fontFamily": font, "weight": 400}
    if size:
        style["fontSize"] = {"magnitude": size, "unit": "PT"}
    if fg:
        style["foregroundColor"] = {"color": color(fg)}
    if bg:
        style["backgroundColor"] = {"color": color(bg)}
    if link:
        style["link"] = {"url": link}
    if bold:
        style["bold"] = True
    return style | {k: v for k, v in more.items() if v}


@dataclass
class Para:
    chars: list  # [letter or element, look]
    kind: str = "NORMAL_TEXT"
    spacing: float | None = None
    bullet: int | None = None  # its level
    start: int = 0
    side: str | None = None
    numbered: bool = False
    border: bool = False

    @classmethod
    def of(cls, *pieces, **more):
        """Pieces are a text, or (text, look)."""
        chars = []
        for piece in pieces:
            text, style = piece if isinstance(piece, tuple) else (piece, {})
            chars += [[c, copy.deepcopy(style)] for c in text] if isinstance(text, str) else [
                [text, copy.deepcopy(style)]]  # fmt: skip
        return cls([*chars, ["\n", copy.deepcopy(chars[-1][1]) if chars else {}]], **more)

    @property
    def text(self):
        return "".join(c for c, _ in self.chars if isinstance(c, str))

    def places(self):
        at = self.start
        for n, (c, _) in enumerate(self.chars):
            yield n, at
            at += wide(c) if isinstance(c, str) else 1

    @property
    def end(self):
        return self.start + sum(wide(c) if isinstance(c, str) else 1 for c, _ in self.chars)

    def runs(self):
        """Neighbors of the same look together: [start, end, text or element, look]"""
        found = []
        for (_, at), (c, style) in zip(self.places(), self.chars, strict=True):
            size = wide(c) if isinstance(c, str) else 1
            last = found[-1] if found else None
            joined = last and isinstance(c, str) and isinstance(last[2], str) and last[3] == style
            if joined:
                last[1], last[2] = at + size, last[2] + c
            else:
                found.append([at, at + size, c, style])
        return found


@dataclass
class Table:
    rows: list  # of rows of cells, which are lists of paragraphs


class SimDoc:
    """A Google document. ``tabs`` is [title, {"": body, "header-1": [...], ...}]."""

    def __init__(self, *body, tabs=None, named=None, suggestion=False, toc=()):
        self.tabs = tabs or [["Tab 1", {"": list(body)}]]
        self.named = named or {"NORMAL_TEXT": look("Georgia", 12)}
        self.version, self.suggestion, self.toc = 1, suggestion, toc

    def paragraphs(self, segment):
        for block in segment:
            if isinstance(block, Table):
                for row in block.rows:
                    for cell in row:
                        yield from cell
            else:
                yield block

    @property
    def text(self):
        return "".join(p.text for _, parts in self.tabs for s in parts.values()
                       for p in self.paragraphs(s))  # fmt: skip

    def json(self):
        return {
            "revisionId": f"rev-{self.version}",
            "documentId": "x",
            "title": "x",
            "tabs": [self._tab(n, t, parts) for n, (t, parts) in enumerate(self.tabs)],
        }

    def _tab(self, n, title, parts):
        styles = [{"namedStyleType": k, "textStyle": v, "paragraphStyle": {"lineSpacing": 115}}
                  for k, v in self.named.items()]  # fmt: skip
        tab = {"namedStyles": {"styles": styles}, "lists": {"L": {"listProperties": {
            "nestingLevels": [{"glyphSymbol": g} for g in "●○■"]}}}}  # fmt: skip
        tab["lists"]["N"] = {"listProperties": {"nestingLevels": [{"glyphType": "DECIMAL"}] * 3}}
        content, at = [{"endIndex": 1, "sectionBreak": {"sectionStyle": {}}}], 1
        content += self._blocks(parts[""], at)
        tab["body"] = {"content": content}
        for key, segment in parts.items():
            if key:
                part = key.partition("-")[0] + "s"
                tab.setdefault(part, {})[key] = {"content": self._blocks(segment, 0)}
        return {"tabProperties": {"tabId": f"t.{n}", "title": title}, "documentTab": tab}

    def _blocks(self, blocks, at):
        out = []
        for block in blocks:
            if isinstance(block, Table):
                first, rows = at, []
                at += 1
                for row in block.rows:
                    start, cells = at, []
                    at += 1
                    for cell in row:
                        begin = at
                        content = self._blocks(cell, at + 1)
                        at = content[-1]["endIndex"]
                        cells.append({"startIndex": begin, "endIndex": at, "content": content})
                    rows.append({"startIndex": start, "endIndex": at, "tableCells": cells})
                at += 1
                out.append(
                    {
                        "startIndex": first,
                        "endIndex": at,
                        "table": {
                            "rows": len(rows),
                            "columns": len(block.rows[0]),
                            "tableRows": rows,
                        },
                    }
                )
            else:
                block.start = at
                out.append(self._paragraph(block))
                at = block.end
        return out

    def _paragraph(self, p):
        elements = []
        for start, end, what, style in p.runs():
            e = {"startIndex": start, "endIndex": end}
            if isinstance(what, str):
                e["textRun"] = {"content": what, "textStyle": copy.deepcopy(style)}
                if self.suggestion:
                    e["textRun"]["suggestedInsertionIds"] = ["s"]
            else:
                e |= copy.deepcopy(what)
            elements.append(e)
        style = {"namedStyleType": p.kind}
        if p.spacing:
            style["lineSpacing"] = p.spacing
        if p.side:
            style["alignment"] = p.side
        if p.border:
            style["borderBottom"] = {"width": {"magnitude": 1, "unit": "PT"}, "dashStyle": "SOLID"}
        out = {"elements": elements, "paragraphStyle": style}
        if p.bullet is not None:
            kind = "N" if p.numbered else "L"
            out["bullet"] = {"listId": kind, "textStyle": copy.deepcopy(p.chars[-1][1])} | (
                {"nestingLevel": p.bullet} if p.bullet else {})  # fmt: skip
        return {"startIndex": p.start, "endIndex": p.end, "paragraph": out}

    # -- edits ---------------------------------------------------------------

    def batch(self, body):
        if body.get("writeControl", {}).get("requiredRevisionId") != f"rev-{self.version}":
            refuse("The required revision ID does not match the latest revision")
        self.json()
        for request in body["requests"]:
            ((name, what),) = request.items()
            getattr(self, "_" + name)(what)
            self.json()  # the positions after it
        self.version += 1

    def _segment(self, place):
        parts = self.tabs[int(place.get("tabId", "t.0").removeprefix("t."))][1]
        return list(self.paragraphs(parts[place.get("segmentId", "")]))

    def _range(self, span):
        """(paragraph, first letter, last letter + 1) for each paragraph in it"""
        start, end = span.get("startIndex", 0), span["endIndex"]
        found, edges = [], set()
        if start >= end:
            refuse("empty range")
        for p in self._segment(span):
            edges |= {at for _, at in p.places()} | {p.end}
            inside = [n for n, at in p.places() if start <= at < end]
            if inside:
                found.append((p, inside[0], inside[-1] + 1))
        if not found or not {start, end} <= edges:
            refuse("The range is not in the text, or cuts a letter in two")
        return found

    def _insertText(self, what):
        at = what["location"].get("index", 0)
        for p in self._segment(what["location"]):
            places = {place: n for n, place in p.places()}
            if at in places:
                n = places[at]
                style = p.chars[n - 1 if n else 0][1]
                p.chars[n:n] = [[c, copy.deepcopy(style)] for c in what["text"]]
                return
        refuse("The index is not inside a paragraph")

    def _deleteContentRange(self, what):
        for p, first, last in self._range(what["range"]):
            if any(c == "\n" for c, _ in p.chars[first:last]):
                refuse("Cannot delete the line end here")
            del p.chars[first:last]

    def _updateTextStyle(self, what):
        fields = what["fields"].split(",")
        for p, first, last in self._range(what["range"]):
            if first == 0 and p.chars[last:] and p.chars[last][0] == "\n":
                last += 1
            parent = self.named.get(p.kind, {}) or self.named["NORMAL_TEXT"]
            for _, style in p.chars[first:last]:
                for f in fields:
                    style.pop(f, None)
                    if f in what["textStyle"] and what["textStyle"][f] != parent.get(f):
                        style[f] = copy.deepcopy(what["textStyle"][f])

    def _updateParagraphStyle(self, what):
        assert what["fields"] in ("lineSpacing", "namedStyleType")
        for p, _, _ in self._range(what["range"]):
            if what["fields"] == "namedStyleType":  # which takes its own spacing along
                p.kind, p.spacing = what["paragraphStyle"]["namedStyleType"], None
            else:
                p.spacing = what["paragraphStyle"]["lineSpacing"]

    def _updateDocumentTabProperties(self, what):
        assert what["fields"] == "title"
        props = what["tabProperties"]
        self.tabs[int(props["tabId"].removeprefix("t."))][0] = props["title"]


class SimDeck:
    """Slides: a list of slides, each a list of (name, paragraphs or table, more)."""

    def __init__(self, *slides, autofit=None):
        self.slides, self.autofit, self.version = list(slides), autofit or {}, 1

    def _boxes(self):
        for s, boxes in enumerate(self.slides):
            for n, content in enumerate(boxes):
                yield f"box-{s}-{n}", content

    @property
    def text(self):
        return "".join(p.text for _, box in self._boxes() for p in self._all(box))

    @staticmethod
    def _all(box):
        if isinstance(box, Table):
            return [p for row in box.rows for cell in row for p in cell]
        return box

    @staticmethod
    def _style(style):
        out = {k: copy.deepcopy(v) for k, v in style.items()}
        for key in ("foregroundColor", "backgroundColor"):
            if key in out:
                out[key] = {"opaqueColor": out[key]["color"]}
        if "weightedFontFamily" in out:
            out["fontFamily"] = out["weightedFontFamily"]["fontFamily"]
        return out

    def _text(self, paragraphs):
        elements, at = [], 0
        for p in paragraphs:
            p.start = at
            marker = {"style": {"lineSpacing": 100}}
            if p.bullet is not None:
                marker["bullet"] = {"listId": "L", "glyph": "●", "nestingLevel": p.bullet}
            elements.append({"startIndex": at, "endIndex": p.end, "paragraphMarker": marker})
            for start, end, what, style in p.runs():
                elements.append(
                    {
                        "startIndex": start,
                        "endIndex": end,
                        "textRun": {"content": what, "style": self._style(style)},
                    }
                )
            at = p.end
        for e in elements:
            if not e["startIndex"]:
                del e["startIndex"]
        return {"textElements": elements}

    def json(self):
        slides = []
        for s, boxes in enumerate(self.slides):
            elements = []
            for n, box in enumerate(boxes):
                fid = f"box-{s}-{n}"
                if isinstance(box, Table):
                    rows = [{"tableCells": [{"text": self._text(c)} for c in row]}
                            for row in box.rows]  # fmt: skip
                    elements.append({"objectId": fid, "table": {"tableRows": rows}})
                else:
                    fit = {"autofitType": self.autofit.get(fid, "NONE")}
                    elements.append({"objectId": fid, "shape": {
                        "shapeProperties": {"autofit": fit}, "text": self._text(box)}})  # fmt: skip
            slides.append({"objectId": f"slide-{s}", "pageElements": elements})
        return {"revisionId": f"rev-{self.version}", "slides": slides, "layouts": [], "masters": []}

    def batch(self, body):
        if body.get("writeControl", {}).get("requiredRevisionId") != f"rev-{self.version}":
            refuse("The required revision ID does not match the latest revision")
        self.json()
        for request in body["requests"]:
            ((name, what),) = request.items()
            box = dict(self._boxes())[what["objectId"]]
            if "cellLocation" in what:
                cell = what["cellLocation"]
                box = box.rows[cell.get("rowIndex", 0)][cell.get("columnIndex", 0)]
            getattr(self, "_" + name)(what, box)
            if name != "updateTextStyle":
                self.autofit.pop(what["objectId"], None)
            self.json()
        self.version += 1

    def _range(self, what, box):
        span = what["textRange"]
        assert span["type"] == "FIXED_RANGE"
        found, edges = [], set()
        for p in box:
            edges |= {at for _, at in p.places()} | {p.end}
            inside = [n for n, at in p.places() if span["startIndex"] <= at < span["endIndex"]]
            if inside:
                found.append((p, inside[0], inside[-1] + 1))
        if not found or not {span["startIndex"], span["endIndex"]} <= edges:
            refuse("The range is not in the text")
        return found

    def _insertText(self, what, box):
        for p in box:
            places = {place: n for n, place in p.places()}
            if what["insertionIndex"] in places:
                n = places[what["insertionIndex"]]
                style = p.chars[n][1]
                p.chars[n:n] = [[c, copy.deepcopy(style)] for c in what["text"]]
                return
        refuse("The insertion index is not in the text")

    def _deleteText(self, what, box):
        for p, first, last in self._range(what, box):
            del p.chars[first:last]

    def _updateTextStyle(self, what, box):
        for p, first, last in self._range(what, box):
            for _, style in p.chars[first:last]:
                for f in what["fields"].split(","):
                    style.pop(f, None)
                    if f in what["style"]:
                        value = copy.deepcopy(what["style"][f])
                        if "opaqueColor" in value:
                            value = {"color": value["opaqueColor"]}
                        style[f] = value


@dataclass
class Cell:
    value: object = None  # a text, a number, a bool, or a function of the book for a formula
    font: str | None = None
    size: float | None = None
    fg: str | None = None
    bg: str | None = None
    note: str = ""
    formula: str = ""
    more: dict = field(default_factory=dict)  # such as dataValidation or textFormatRuns
    typed: bool = False  # a text that looks like an error and is none
    spilled: bool = False  # filled in by a formula in another cell


class SimBook:
    """``tabs`` maps a title to {(row, column): Cell}."""

    def __init__(self, tabs, rows=20, columns=6, heights=None, font="Georgia", merges=(),
                 widths=None, grid=None, named=(), theme=None, **extra):  # fmt: skip
        """``extra`` is what Google says of each tab, such as protectedRanges."""
        self.tabs, self.font, self.extra, self.grid = tabs, font, extra, grid or {}
        self.size = {t: {"ROWS": rows, "COLUMNS": columns} for t in tabs}
        self.widths = {(t, c): 100 for t in tabs for c in range(columns)} | (widths or {})
        self.named, self.theme = list(named), theme or {}
        self.heights = {(t, r): 21 for t in tabs for r in range(rows)} | (heights or {})
        self.ids = {t: 100 + n for n, t in enumerate(tabs)}
        self.merges = list(merges)

    def shows(self, title, at):
        cell = self.tabs[title].get(at)
        value = cell.value(self) if cell and callable(cell.value) else cell and cell.value
        return "" if value is None else value

    @property
    def text(self):
        return "\n".join(str(self.shows(t, at)) for t in self.tabs for at in sorted(self.tabs[t]))

    def book(self):
        colors = [{"colorType": k, "color": color(v)} for k, v in self.theme.items()]
        return {"properties": {"defaultFormat": {"textFormat": {"fontFamily": self.font}},
                               "spreadsheetTheme": {"themeColors": colors}},
                "namedRanges": self.named,
                "sheets": [{"properties": {"sheetId": self.ids[t], "title": t, "sheetType": "GRID",
                                           "gridProperties": self._grid(t)},
                            **({"merges": self.merges} if self.merges else {}), **self.extra}
                           for t in self.tabs]}  # fmt: skip

    def _grid(self, title):
        size = self.size[title]
        return {"rowCount": size["ROWS"], "columnCount": size["COLUMNS"], **self.grid}

    def data(self, title):
        cells = self.tabs[title]
        last = max((r for r, _ in cells), default=-1)
        rows = []
        for r in range(last + 1):
            width = max((c for row, c in cells if row == r), default=-1)
            rows.append({"values": [self._cell(title, (r, c)) for c in range(width + 1)]})
        size = self.size[title]
        return {"rowData": rows,
                "rowMetadata": [{"pixelSize": self.heights[title, r]} for r in range(size["ROWS"])],
                "columnMetadata": [{"pixelSize": self.widths[title, c]}
                                   for c in range(size["COLUMNS"])]}  # fmt: skip

    def _cell(self, title, at):
        cell = self.tabs[title].get(at)
        if cell is None:
            return {}
        out, value = copy.deepcopy(cell.more), self.shows(title, at)
        if cell.value is not None and cell.value != "":
            kind = (
                "boolValue"
                if isinstance(value, bool)
                else "numberValue"
                if isinstance(value, (int, float))
                else "stringValue"
            )
            shown = str(value).upper() if isinstance(value, bool) else str(value)
            if str(value).startswith("#") and not cell.typed:
                kind, value = "errorValue", {"type": "REF"}
            entered = {"formulaValue": cell.formula} if cell.formula else {kind: value}
            out |= {"userEnteredValue": entered, "effectiveValue": {kind: value},
                    "formattedValue": shown}  # fmt: skip
            if cell.spilled:
                del out["userEnteredValue"]
        if cell.note:
            out["note"] = cell.note
        text, whole = {}, {}
        if cell.font:
            text["fontFamily"] = cell.font
        if cell.size:
            text["fontSize"] = cell.size
        if cell.fg:  # Google gives each color twice
            text |= {"foregroundColor": color(cell.fg)["rgbColor"],
                     "foregroundColorStyle": color(cell.fg)}  # fmt: skip
        if cell.bg:
            whole |= {"backgroundColor": color(cell.bg)["rgbColor"],
                      "backgroundColorStyle": color(cell.bg)}  # fmt: skip
        given = out.pop("userEnteredFormat", {})
        text = given.get("textFormat", {}) | text
        whole = given | whole
        if text:
            whole["textFormat"] = text
        if whole:
            out["userEnteredFormat"] = whole
        plain = {"fontFamily": self.font, "fontSize": 10, "foregroundColorStyle": color("#000000")}
        out["effectiveFormat"] = {"backgroundColorStyle": color("#ffffff")} | whole | {
            "textFormat": plain | text}  # fmt: skip
        return out

    def batch(self, body):
        """All or nothing, and no way to ask for a version."""
        kept = copy.deepcopy((self.tabs, self.heights, self.widths, self.size))
        try:
            for request in body["requests"]:
                ((name, what),) = request.items()
                getattr(self, "_" + name)(what)
        except Exception:
            self.tabs, self.heights, self.widths, self.size = kept
            raise

    def _title(self, number):
        return next(t for t, n in self.ids.items() if n == number)

    def _updateCells(self, what):
        start = what["start"]
        cells = self.tabs[self._title(start["sheetId"])]
        cell = cells.setdefault((start["rowIndex"], start["columnIndex"]), Cell())
        ((new,),) = [row["values"] for row in what["rows"]]
        for f in what["fields"].split(","):
            if f == "userEnteredValue":
                cell.more.pop("textFormatRuns", None)
                (cell.value,) = new.get(f, {"": None}).values()
                assert not str(cell.value).startswith("="), "a text must not become a formula"
            elif f == "note":
                cell.note = new.get("note", "")
            elif f == "textFormatRuns":
                if f in new:
                    cell.more[f] = copy.deepcopy(new[f])
            else:
                refuse(f)

    def _repeatCell(self, what):
        span, title = what["range"], self._title(what["range"]["sheetId"])
        path = what["fields"].removeprefix("userEnteredFormat.")
        key = {
            "textFormat.fontFamily": "font",
            "textFormat.fontSize": "size",
            "textFormat.foregroundColorStyle": "fg",
            "backgroundColorStyle": "bg",
        }[path]
        value = what["cell"]["userEnteredFormat"]
        for part in path.split("."):
            value = (value or {}).get(part)
        if key in ("fg", "bg") and value:
            rgb = [round(value["rgbColor"].get(n, 0) * 255) for n in ("red", "green", "blue")]
            value = "#{:02x}{:02x}{:02x}".format(*rgb)
        for r in range(span["startRowIndex"], span["endRowIndex"]):
            for c in range(span["startColumnIndex"], span["endColumnIndex"]):
                setattr(self.tabs[title].setdefault((r, c), Cell()), key, value)

    def _updateDimensionProperties(self, what):
        span, title = what["range"], self._title(what["range"]["sheetId"])
        sizes = self.heights if span["dimension"] == "ROWS" else self.widths
        for n in range(span["startIndex"], span["endIndex"]):
            assert n < self.size[title][span["dimension"]]
            sizes[title, n] = what["properties"]["pixelSize"]

    def _setDataValidation(self, what):
        span, rule = what["range"], copy.deepcopy(what["rule"])
        values = rule["condition"].get("values", [])
        if len(values) > 2 or any(v["userEnteredValue"][:1] in "=+" for v in values):
            refuse("Invalid data validation")
        del rule["strict"]  # Google says it only in some answers
        for r in range(span["startRowIndex"], span["endRowIndex"]):
            for c in range(span["startColumnIndex"], span["endColumnIndex"]):
                cell = self.tabs[self._title(span["sheetId"])].setdefault((r, c), Cell())
                cell.more["dataValidation"] = copy.deepcopy(rule)

    def _deleteDimension(self, what):
        """Only at the end of a tab. What lies there goes with it."""
        span = what["range"]
        title, side, start = self._title(span["sheetId"]), span["dimension"], span["startIndex"]
        size = self.size[title]
        frozen = self.grid.get("frozenRowCount" if side == "ROWS" else "frozenColumnCount", 0)
        if span["endIndex"] != size[side] or start < 1 or 0 < start <= frozen:
            refuse("You can't delete all the rows or columns that are not frozen")
        n = 0 if side == "ROWS" else 1
        self.tabs[title] = {at: c for at, c in self.tabs[title].items() if at[n] < start}
        size[side] = start


# -- turning Office files into Google files -------------------------------------------------


def from_word(data):
    d = docx.Document(io.BytesIO(data))

    def para(p):
        style = p.style.name
        kind = f"HEADING_{style[-1]}" if style.startswith("Heading") else "NORMAL_TEXT"
        pieces = []
        for part in p.iter_inner_content():
            link = getattr(part, "address", None)
            for r in getattr(part, "runs", [part]):
                font = r.font.name or p.style.font.name
                size = r.font.size or p.style.font.size
                rgb = r.font.color.rgb or p.style.font.color.rgb  # also what a theme comes to
                fg = rgb and f"#{rgb}".lower()
                marks = {"bold": r.font.bold or p.style.font.bold, "italic": r.font.italic,
                         "underline": r.font.underline, "strikethrough": r.font.strike}  # fmt: skip
                pieces.append(
                    (
                        r.text.replace("\n", "\v"),
                        look(font, size and size.pt, fg, link=link, **marks),
                    )
                )
        spacing = p.paragraph_format.line_spacing
        made = Para.of(*pieces, kind=kind, spacing=spacing and spacing * 100)
        made.side = {1: "CENTER", 2: "END", 3: "JUSTIFIED"}.get(p.alignment)
        if style.startswith("List "):
            made.bullet, made.numbered = 0, "Number" in style
        return made

    blocks = []
    for block in d.iter_inner_content():
        if hasattr(block, "rows"):
            blocks.append(Table([[[para(p) for p in c.paragraphs] for c in r.cells]
                                 for r in block.rows]))  # fmt: skip
        else:
            blocks.append(para(block))
    return SimDoc(*blocks)


def from_excel(data):
    shown = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    typed = openpyxl.load_workbook(io.BytesIO(data))
    tabs = {}
    for tab in shown:
        tabs[tab.title] = {}
        for row in tab.iter_rows():
            for c in row:
                fill = c.fill.fgColor.rgb if c.fill.fill_type == "solid" else None
                bg = f"#{fill[-6:].lower()}" if isinstance(fill, str) else None
                if c.value is None:
                    if bg:
                        tabs[tab.title][c.row - 1, c.column - 1] = Cell(bg=bg)
                    continue
                formula = typed[tab.title][c.coordinate].value
                formula = formula if str(formula).startswith("=") else ""
                value = (lambda v: lambda _: v)(c.value) if formula else c.value
                tabs[tab.title][c.row - 1, c.column - 1] = Cell(
                    value, c.font.name, c.font.sz, bg=bg,
                    formula=formula, more=_format(c))  # fmt: skip
    return SimBook(tabs, rows=30, columns=10, font="Arial")


def _format(c):
    """How Google keeps the number format, the weight and the side of an Excel cell."""
    if c.number_format == "General" and not c.font.b and not c.alignment.horizontal:
        return {}
    dated = c.is_date
    return {"userEnteredFormat": {
        "numberFormat": {"type": "DATE" if dated else "NUMBER", "pattern": c.number_format},
        "horizontalAlignment": (c.alignment.horizontal or "").upper(),
        "textFormat": {"bold": bool(c.font.b)}}}  # fmt: skip


def from_powerpoint(data):
    slides = []
    for slide in pptx.Presentation(io.BytesIO(data)).slides:
        boxes = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                boxes.append([Para.of(*((r.text, look(r.font.name, link=r.hyperlink.address))
                                        for r in p.runs))
                              for p in shape.text_frame.paragraphs])  # fmt: skip
        slides.append(boxes)
    return SimDeck(*slides)


CONVERT = {DOCX: from_word, XLSX: from_excel, PPTX: from_powerpoint}


# -- the Drive around the files -------------------------------------------------------------

NEW = {"create", "docs batch", "deck batch", "batch", "values", "clear", "update"}
ALLOWED = {"canEdit": True, "canRename": True, "canTrash": True, "canMoveItemWithinDrive": True}


class Workspace(FakeGoogle):
    """A whole account, seen through a sign-in that may write or through one that may not."""

    def __init__(self, account="account-a"):
        super().__init__(account)
        self.metas["root"]["ownedByMe"] = True
        self.scopes = drive.SCOPES
        self.notes = {}  # file ID: {comment ID: the text it is about}
        self.writes = []  # (what, file ID) of every request that changed something
        self.edited = lambda meta, made: None  # called before a converted file is stored
        self.before = {}  # (call, file ID): what happens just before it, once
        self.clock = 0

    def seen_with(self, scopes):
        google = self

        class Access:
            def __getattr__(self, name):
                def call(*args, **more):
                    google.scopes = scopes
                    return getattr(google, name)(*args, **more)

                return call

        return Access()

    def _answer(self, call, fid, answer):
        scopes, own = self.scopes, fid.startswith("made-by-tool") or call == "create"

        def checked():
            if call in NEW:
                if scopes != drive.WRITE_SCOPES and not own:
                    raise http_error(403, "insufficientPermissions")
                self.writes.append((call, fid))
            result = answer() if callable(answer) else answer
            if call in NEW and fid in self.metas:
                self._touch(fid)
            return result

        request = super()._answer(call, fid, checked)
        go = request.answer

        def first():
            event = self.before.pop((call, fid), None)
            if event:
                event()
            return go()

        return support.Request(first)

    def _touch(self, fid):
        self.clock += 1
        self.metas[fid]["modifiedTime"] = (
            f"2026-05-01T00:{self.clock // 60:02}:{self.clock % 60:02}Z"
        )

    # -- files ---------------------------------------------------------------

    def folder(self, name, parent="root", **more):
        fid = super().folder(name, parent)
        self.metas[fid] |= {"ownedByMe": True, "capabilities": dict(ALLOWED)} | more
        return fid

    def add(self, fid, name, content, parent="root", mime=DOC, **more):
        more = {"capabilities": dict(ALLOWED)} | more
        if isinstance(content, bytes):
            more["md5Checksum"] = hashlib.md5(content, usedforsecurity=False).hexdigest()
            more["size"] = str(len(content))
        super().add(fid, name, content, parent, mime, **more)

    def edit(self, fid, change):
        """The person changes something in Google while nobody looks."""
        change(self.content[fid])
        if hasattr(self.content[fid], "version"):
            self.content[fid].version += 1
        self._touch(fid)

    def comments(self):
        def listed(fileId, **_):
            found = [{"id": i, "quotedFileContent": {"value": v}, "resolved": i.startswith("old")}
                     for i, v in self.notes.get(fileId, {}).items()]  # fmt: skip
            return self._answer("comments", fileId,
                                {"comments": found + self.said.get(fileId, [])})  # fmt: skip

        return SimpleNamespace(list=listed)

    def _list(self, q="", **more):
        inside = re.fullmatch(r"'([^']+)' in parents and name = '(.*)' and trashed = false", q)
        if not inside:
            request = super()._list(q, **more)
            go = request.answer

            def answer():  # the trash is not listed
                page = go()
                page["files"] = [f for f in page["files"] if not f.get("trashed")]
                return page

            return support.Request(answer)
        name = re.sub(r"\\(.)", r"\1", inside[2])
        return self._answer("list", "", lambda: {"files": [
            m for m in self.metas.values() if inside[1] in m.get("parents", [])
            and m["name"].lower() == name.lower() and not m.get("trashed")]})  # fmt: skip

    def _create(self, body, media_body=None, **_):
        if media_body is None:
            return super()._create(body)

        def answer():
            data = media_body.getbytes(0, media_body.size())
            kept = body["mimeType"] == media_body.mimetype()  # an Office file that stays one
            made = data if kept else CONVERT[media_body.mimetype()](data)
            fid = f"made-by-tool-{next(self.ids):04}"
            more = {k: v for k, v in body.items() if k not in ("name", "mimeType", "parents")}
            self.add(fid, body["name"], made, body["parents"][0], body["mimeType"], **more)
            self.edited(self.metas[fid], made)
            return self.metas[fid]

        return self._answer("create", "", answer)

    def _update(self, fileId, body, addParents=None, removeParents=None, **_):
        def answer():
            meta = self.metas[fileId]
            if addParents:
                assert meta["parents"] == [removeParents]
                meta["parents"] = [addParents]
            for key in ("name", "trashed"):
                if key in body:
                    meta[key] = body[key]
            meta.setdefault("properties", {}).update(body.get("properties", {}))
            return meta

        return self._answer("update", fileId, answer)

    # -- contents ------------------------------------------------------------

    def documents(self):
        return self._texts("doc", "docs batch", "documentId")

    def presentations(self):
        return self._texts("deck", "deck batch", "presentationId")

    def _texts(self, read, write, key):
        def content(fid):
            held = self.content[fid]
            return held.json() if hasattr(held, "json") else held

        return SimpleNamespace(
            get=lambda **a: self._answer(read, a[key], lambda: content(a[key])),
            batchUpdate=lambda **a: self._answer(
                write, a[key], lambda: self._whole(a[key], a["body"])),
        )  # fmt: skip

    def _whole(self, fid, body):
        kept = copy.deepcopy(self.content[fid])
        try:
            self.content[fid].batch(body)
        except Exception:
            self.content[fid] = kept
            raise
        return {}

    def _book(self, spreadsheetId, ranges=None, fields="", **_):
        held = self.content.get(spreadsheetId)
        if not isinstance(held, SimBook):
            return super()._book(spreadsheetId, ranges, fields)

        def answer():
            if ranges is None:  # only what was asked for
                book = held.book()
                book["sheets"] = [{k: v for k, v in s.items() if re.search(rf"\b{k}\b", fields)}
                                  for s in book["sheets"]]  # fmt: skip
                return book
            out = []
            for r in ranges:
                title, cells = r.rsplit("!", 1)
                title = title.strip("'").replace("''", "'")
                first, last = (int(part) for part in cells.split(":"))
                data = held.data(title)
                out.append({"properties": {"title": title}, "data": [
                    {"startRow": first - 1, "rowData": data["rowData"][first - 1 : last],
                     "rowMetadata": data["rowMetadata"][first - 1 : last],
                     "columnMetadata": data["columnMetadata"]}]})  # fmt: skip
            return {"sheets": out}

        return self._answer("book", spreadsheetId, answer)

    def _values_batch(self, spreadsheetId, ranges, valueRenderOption):
        assert valueRenderOption == "FORMULA"
        held = self.content[spreadsheetId]

        def one(place):
            title, _, cell = place.rpartition("!")
            title = title.strip("'").replace("''", "'")
            m = re.fullmatch(r"([A-Z]+)(\d+)", cell)
            at = (int(m[2]) - 1, openpyxl.utils.column_index_from_string(m[1]) - 1)
            c = held.tabs[title].get(at)
            if c is None or c.value in (None, ""):
                return {}
            return {"values": [[c.formula or c.value]]}

        return self._answer("cells", spreadsheetId,
                            lambda: {"valueRanges": [one(r) for r in ranges]})  # fmt: skip

    def _batch(self, spreadsheetId, body):
        if isinstance(self.content.get(spreadsheetId), SimBook):
            return self._answer(
                "batch", spreadsheetId, lambda: self.content[spreadsheetId].batch(body) or {}
            )
        return super()._batch(spreadsheetId, body)

    # -- the review Sheet, as a person sees it --------------------------------

    @property
    def sheet(self):
        """The ID of the review Sheet."""
        (fid,) = [
            m["id"]
            for m in self.made
            if "drivenormReport" in m.get("properties", {}) and not m.get("trashed")
        ]
        return fid

    def rows(self, tab="FINDINGS"):
        """What each row says, and what the ledger on this computer knows about it."""
        head, *rows = self.grids[self.sheet][tab]
        rows = [
            dict(zip(head, [*map(str, r)] + [""] * (len(head) - len(r)), strict=False))
            for r in rows
        ]
        return rows if tab == "FILES" else [r | self._known(r["ID"]) for r in rows]

    @staticmethod
    def _known(item):
        for path in Path(os.environ["DRIVENORM_HOME"]).glob("accounts/*/changes.sqlite"):
            with closing(sqlite3.connect(path)) as db:
                for raw, outcome, detail in db.execute(
                    "SELECT proposal, outcome, detail FROM items WHERE id = ?", (item,)
                ):
                    if raw:
                        p = Proposal.from_json(raw)
                        return {
                            "Check": p.check, "Change": p.change, "Now": exact(p.now),
                            "Proposed": exact(p.then), "Where": p.where, "Places": p.count,
                            "Operation": OPERATIONS[p.operation], "Evidence": p.why,
                            "Judged by": p.basis, "Please note": p.note, "Folder": p.folder,
                            "Outcome": f"{outcome}: {detail}" if detail else outcome,
                        }  # fmt: skip
        return {}

    def decide(self, answer, tab="FINDINGS", **where):
        """Choose ``answer`` in each row of which this is so. Returns how many."""
        column = self.grids[self.sheet][tab][0].index(
            "Decision" if tab == "FINDINGS" else "File decision")  # fmt: skip
        found = [n for n, r in enumerate(self.rows(tab), 1)
                 if all(r.get(k.replace("_", " ")) == v for k, v in where.items())]  # fmt: skip
        for n in found:
            self.grids[self.sheet][tab][n][column] = answer
        return len(found)

    @property
    def active(self):
        """Every file of the person that is not in the trash, without what this tool reports."""
        return {m["name"]: m for m in self.metas.values()
                if m["mimeType"] != drive.FOLDER and not m.get("trashed")
                and "drivenormReport" not in m.get("properties", {})}  # fmt: skip


def sign_in(monkeypatch, home, google, write=True):
    """Both sign-ins, each with its own permissions."""
    support.sign_in(monkeypatch, home, google)
    token = (home / "token.json").read_text("utf-8")
    if write:
        import json

        (home / "write-token.json").write_text(
            json.dumps(json.loads(token) | {"scopes": drive.WRITE_SCOPES}), "utf-8")  # fmt: skip
    monkeypatch.setattr(drive, "load_credentials", lambda path, scopes: (
        drive.read_token(path, scopes) and SimpleNamespace(scopes=scopes)))  # fmt: skip
    monkeypatch.setattr(
        drive, "build", lambda *_, credentials, **__: google.seen_with(credentials.scopes)
    )
    monkeypatch.setattr(drive, "SECONDS_PER_SHEETS_READ", 0)
    monkeypatch.setattr(drive.Drive, "execute", lambda self, request, **how: (
        drive.execute(request, **how)))  # fmt: skip
    return google


__all__ = ["SHEET", "SLIDES"]
