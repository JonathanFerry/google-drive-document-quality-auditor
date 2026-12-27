"""An Office file and the Google file made from it: can it be converted without a loss that
nobody would notice, and did it work?

Google does not say what a conversion drops. So this goes the other way round: only files
made of parts and elements on a short list are converted, and afterwards the text, the
tables, the links, the formulas and the main formatting of both files are compared.
"""

from __future__ import annotations

import datetime
import math
import re
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

import docx
import openpyxl
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from lxml import etree
from openpyxl.styles.colors import COLOR_INDEX
from openpyxl.styles.numbers import is_date_format
from openpyxl.utils.datetime import to_excel

from drivenorm.drive import FORMATS, GOOGLE_SHEET, OFFICE, Json
from drivenorm.facts import FileFacts
from drivenorm.normalize.book import Book
from drivenorm.normalize.models import UNSURE, Spot, clipped, shown
from drivenorm.normalize.words import TEXT_CHECKS, instances, nth
from drivenorm.readers import gdoc, gslides
from drivenorm.readers.excel import _color
from drivenorm.readers.local import read_office

TARGETS = {
    OFFICE + "wordprocessingml.document": "application/vnd.google-apps.document",
    OFFICE + "spreadsheetml.sheet": GOOGLE_SHEET,
    OFFICE + "presentationml.presentation": "application/vnd.google-apps.presentation",
}
# Every other part of an Office file is a reason to leave it alone.
_COMMON = (r"docMetadata/LabelInfo\.xml|"
           r"\[Content_Types\]\.xml|.*\.rels|docProps/.*\.(xml|jpeg|jpg|png|emf|wmf)|"
           r"customXml/.*\.xml|(word|xl|ppt)/printerSettings/.*")  # fmt: skip
PARTS = {
    "Word": rf"{_COMMON}|word/(document|styles|stylesWithEffects|settings|webSettings|fontTable|"
    r"numbering|footnotes|endnotes|(header|footer)\d*|theme/theme\d*)\.xml",
    "Excel": rf"{_COMMON}|xl/(workbook|styles|sharedStrings|calcChain|worksheets/sheet\d+|"
    r"theme/theme\d*)\.xml",
    "PowerPoint": rf"{_COMMON}|ppt/(presentation|presProps|viewProps|tableStyles|"
    r"slides/slide\d+|slideLayouts/slideLayout\d+|slideMasters/slideMaster\d+|"
    r"notesMasters/notesMaster\d+|handoutMasters/handoutMaster\d+|theme/theme\d+)\.xml|"
    r"ppt/(revisionInfo\.xml|changesInfos/.*\.xml)",
}
NAMES = {
    "comments": "comments",
    "media": "pictures",
    "charts": "charts",
    "diagrams": "SmartArt",
    "embeddings": "embedded files",
    "drawing": "drawings",
    "pivot": "pivot tables",
    "externalLinks": "links to other workbooks",
    "tables": "tables with filters",
    "vba": "macros",
    "notesSlides": "speaker notes",
}
# Elements that look or work differently in Google's editors, by the part they are in.
ELEMENTS = {
    "Word": {
        "ins": "tracked changes", "del": "tracked changes", "moveFrom": "tracked changes",
        "drawing": "drawings or pictures", "pict": "drawings or pictures",
        "object": "embedded files", "oMath": "equations", "sdt": "form fields",
        "ffData": "form fields", "framePr": "text frames", "txbxContent": "text boxes",
        "cols": "columns", "altChunk": "embedded files", "documentProtection": "protection",
    },
    "Excel": {
        "conditionalFormatting": "conditional formatting", "dataValidation": "rules for input",
        "sheetProtection": "protection", "workbookProtection": "protection",
        "autoFilter": "filters", "drawing": "drawings", "legacyDrawing": "drawings",
        "oleObjects": "embedded files", "extLst": "newer Excel features",
        "definedName": "named areas", "headerFooter": "printed headers or footers",
        "hyperlink": "links in cells",
    },
    "PowerPoint": {
        "timing": "animations", "transition": "slide transitions", "pic": "pictures",
        "graphicFrame": "tables or charts", "oMath": "equations", "videoFile": "video",
        "AlternateContent": "newer PowerPoint features",
        "fld": "slide numbers or dates",
    },
}  # fmt: skip
ALWAYS_LOST = (
    "The Google file gets a new link: links to the old file lead to the trash. Its creation date "
    "is new. Not compared: page layout, borders, column widths, tab colors, colors of rows or "
    "columns without cells, and in slides positions, sizes and colors. So look at the new file. "
    "The Word, Excel or PowerPoint file stays in Google's trash for 30 days, where you can "
    "restore it."
)
LOOKS = ("font", "body text size", "text size", "bullet", "highlight color")
RUN_LOOKS = ("font", "body text size", "highlight color", "text color", "link color")
FIELD_LINK = re.compile(r'HYPERLINK\s+"([^"]+)"(?:\s+\\l\s+"([^"]+)")?')
THEME = "a color of the theme"
WRITTEN = re.compile(r"word/(document|(header|footer)\d*|footnotes|endnotes)\.xml")


@dataclass
class Texts(FileFacts):
    """Facts that also keep the text, for as long as the conversion takes."""

    texts: list[tuple[str, str]] = field(default_factory=list)
    # For each paragraph its runs, and what each run looks like.
    runs: list[list[dict[str, str]]] = field(default_factory=list)

    def saw(self, where: str, text: str) -> None:
        if text.strip():
            self.texts.append((where, text))
            self.runs.append([])

    def add(
        self, feature: str, value: str, n: int = 1, *, where: str = "", snippet: str = "",
        anchor: str | None = None,
    ) -> None:  # fmt: skip
        super().add(feature, value, n, where=where, snippet=snippet, anchor=anchor)
        if self.kind == "sheet" or not self.runs:
            return
        if feature == "font":  # the first thing that a reader says about each run
            self.runs[-1].append({"text": _bare(snippet)})
        if feature in RUN_LOOKS and self.runs[-1]:
            self.runs[-1][-1][feature] = value

    def tinted(self) -> None:
        if self.runs and self.runs[-1]:
            self.runs[-1][-1]["text color"] = THEME

    def letters(self, look: str) -> Counter[tuple[str, tuple[str, ...]]]:
        """Each paragraph with this look of each of its letters."""
        return Counter(
            ("".join(r["text"] for r in runs),
             tuple(_plain(look, r) for r in runs for _ in r["text"]))
            for runs in self.runs if runs)  # fmt: skip


def _facts(meta: Json) -> Texts:
    kind, fmt = FORMATS[meta["mimeType"]]
    return Texts(meta["id"], meta["name"], kind, fmt)


def read(meta: Json, data: bytes, max_rows: int) -> Texts:
    facts = _facts(meta)
    read_office(data, facts, max_rows)
    return facts


def risks(facts: FileFacts, data: bytes) -> list[str]:
    """What is in this file that a conversion may lose or change."""
    found = dict.fromkeys(facts.notes)
    allowed, elements = re.compile(PARTS[facts.format]), ELEMENTS[facts.format]
    with zipfile.ZipFile(BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            if not allowed.fullmatch(name):
                words = (said for part, said in NAMES.items() if part.lower() in name.lower())
                found[next(words, f"a part named {name}")] = None
                continue
            if name.endswith(".rels") and b'TargetMode="External"' in archive.read(name):
                rels = etree.fromstring(archive.read(name), _parser())
                if any(r.get("TargetMode") == "External"
                       and not r.get("Type", "").endswith(("/hyperlink", "/attachedTemplate"))
                       for r in rels):  # fmt: skip
                    found["content from outside the file"] = None
            if name.endswith(".xml") and not name.startswith(("docProps", "customXml", "[")):
                root = etree.fromstring(archive.read(name), _parser())
                for element in root.iter(etree.Element):
                    tag = etree.QName(element).localname
                    if tag == "cols" and int(element.get(qn("w:num"), "1")) < 2:
                        continue
                    special = _special(name, tag, element)
                    if special:
                        found[special] = None
                    if tag == "extLst" and name in ("xl/styles.xml", "xl/workbook.xml"):
                        continue  # Excel writes settings of its own there into every file
                    if tag in elements and (len(element) or element.attrib or element.text):
                        # Every slide master may hold pictures; only slides are the person's.
                        if "slideLayouts" in name or "Masters" in name:
                            continue
                        found[elements[tag]] = None
    return list(found)


def _special(name: str, tag: str, element: Any) -> str:
    """Things that only their place or setting makes a risk."""
    on = ("1", "true")
    if name.startswith("xl/"):
        if tag in ("row", "col") and element.get("hidden") in on:
            return "hidden rows or columns"
        if tag == "sheet" and element.get("state", "visible") != "visible":
            return "hidden tabs"
    if tag == "sld" and element.get("show") in ("0", "false"):
        return "hidden slides"
    if tag == "hlinkClick" and element.get("action"):
        return "links to a place in the file"
    if not WRITTEN.fullmatch(name):
        return ""
    if tag == "instrText" and "HYPERLINK" in (element.text or ""):
        return "" if FIELD_LINK.search(element.text) else "links to a place in the file"
    if tag == "hyperlink":
        inside = element.get(qn("w:anchor")) and not element.get(qn("r:id"))
        return "links to a place in the file" if inside else ""
    if tag == "pgSz" and element.get(qn("w:orient")) == "landscape":
        return "landscape pages"
    if tag == "sectPr" and element.getparent().tag != qn("w:body"):
        return "several sections"
    return {
        "instrText": "fields, such as page numbers or references",
        "fldSimple": "fields, such as page numbers or references",
        "vanish": "hidden text", "gridSpan": "merged table cells", "vMerge": "merged table cells",
        "titlePg": "another header on the first page",
    }.get(tag, "")  # fmt: skip


def unreadable(facts: FileFacts, data: bytes) -> list[str]:
    """Better found out now than in the middle of a conversion."""
    try:
        if facts.format == "Word":
            _structure(data, {})
        elif facts.format == "Excel":
            openpyxl.load_workbook(BytesIO(data))
    except Exception as error:  # these libraries fail in many ways on odd files
        return [f"its structure, which cannot be compared ({type(error).__name__})"]
    return []


def _parser() -> etree.XMLParser:
    return etree.XMLParser(resolve_entities=False, no_network=True)


def differences(old: Texts, data: bytes, new: Any, meta: Json) -> list[str]:
    """What is not the same in the Google file. ``new`` is Google's answer for it."""
    facts = _facts(meta)
    if isinstance(new, Book):
        return _sheet(data, new)
    (gdoc if facts.kind == "doc" else gslides).read(new, facts)
    said = []
    slides = facts.kind == "slide"

    def words(texts: Iterable[tuple[str, str]]) -> Counter[tuple[str, str]]:
        return Counter((w if slides else "", " ".join(t.split())) for w, t in texts)

    lost, added = words(old.texts) - words(facts.texts), words(facts.texts) - words(old.texts)
    if lost or added:
        said.append(f"the text ({lost.total():,} paragraphs missing, {added.total():,} new)")
    for look in LOOKS:
        if set(old.counts.get(look, ())) != set(facts.counts.get(look, ())):
            said.append(look)
    if not lost and not added:
        looks = ("font", "highlight color") if slides else RUN_LOOKS[:-1]
        said += [look for look in looks if look not in said
                 and not _same_letters(old.letters(look), facts.letters(look))]  # fmt: skip
    if slides and _slide_links(data) != set(_links(new)):
        said.append("the links")
    if facts.kind == "doc":
        said += [what for what, a, b in _structure(data, new) if a != b]
    elif len(new.get("slides", [])) != _slides(data):
        said.append("the number of slides")
    return said


def _plain(look: str, run: dict[str, str]) -> str:
    if look == "text color" and "link color" in run:
        return "a link"  # each program has its own color for them
    value = run.get(look, "")
    return "" if (look, value) == ("text color", "#000000") else value  # the same as none


def _same_letters(old: Counter[Any], new: Counter[Any]) -> bool:
    """A color of the theme can be any color in Google Docs, but it has to be one."""
    left = list((new - old).elements())
    for text, looks in (old - new).elements():
        for other in left:
            if other[0] == text and all(
                a == b or "a link" in (a, b) or (a == THEME and b)
                for a, b in zip(looks, other[1], strict=False)
            ):
                left.remove(other)
                break
        else:
            return False
    return not left


def _slide_links(data: bytes) -> set[str]:
    links = set()
    with zipfile.ZipFile(BytesIO(data)) as archive:
        for name in archive.namelist():
            if re.fullmatch(r"ppt/slides/_rels/slide\d+\.xml\.rels", name):
                links |= {r.get("Target", "").rstrip("/")
                          for r in etree.fromstring(archive.read(name), _parser())
                          if r.get("Type", "").endswith("/hyperlink")}  # fmt: skip
    return links


def _slides(data: bytes) -> int:
    with zipfile.ZipFile(BytesIO(data)) as archive:
        return sum(bool(re.fullmatch(r"ppt/slides/slide\d+\.xml", n)) for n in archive.namelist())


def _structure(data: bytes, doc: Json) -> list[tuple[str, Any, Any]]:
    body = docx.Document(BytesIO(data))
    grid = [(len(t.rows), len(t.columns)) for t in body.tables]
    links = {link for part in body.part.package.iter_parts() for link in _word_links(part)}
    outline = [
        (int(p.style.name[-1]), " ".join(p.text.split()))
        for p in body.paragraphs
        if p.style is not None and p.text.strip()
        and re.fullmatch(r"Heading [1-6]", p.style.name or "")
    ]  # fmt: skip
    new_grid, new_links, new_outline = [], set[str](), []
    for tab in gdoc._tabs(doc.get("tabs", [])):
        for element in tab.get("documentTab", {}).get("body", {}).get("content", []):
            if "table" in element:
                new_grid.append((element["table"].get("rows"), element["table"].get("columns")))
            if "paragraph" in element:
                p = element["paragraph"]
                kind = p.get("paragraphStyle", {}).get("namedStyleType", "")
                text = "".join(e.get("textRun", {}).get("content", "") for e in p["elements"])
                if kind.startswith("HEADING_") and text.strip():
                    new_outline.append((int(kind[-1]), " ".join(text.split())))
        new_links |= set(_links(tab))
    return [("the tables", grid, new_grid), ("the links", links, new_links),
            ("the headings", outline, new_outline),
            *_dress(list(_word_looks(body)), list(_google_looks(doc)))]  # fmt: skip


def _word_links(part: Any) -> Iterable[str]:
    links = {i: r.target_ref for i, r in part.rels.items()
             if r.reltype.endswith("/hyperlink") and r.is_external}  # fmt: skip
    root = getattr(part, "element", None)
    for link in root.iter(qn("w:hyperlink")) if root is not None else ():
        target, place = link.get(qn("r:id")), link.get(qn("w:anchor"))
        if target in links and place and "#" not in links[target]:
            links[target] += f"#{place}"
    for code in root.iter(qn("w:instrText")) if root is not None else ():
        for url, place in FIELD_LINK.findall(code.text or ""):
            links[url, place] = f"{url}#{place}" if place else url
    return [link.rstrip("/") for link in links.values()]


MARKS = ("bold", "italic", "underline", "strike")
SIDES = {
    "center": "CENTER",
    "right": "END",
    "end": "END",
    "both": "JUSTIFIED",
    "distribute": "JUSTIFIED",
}
Look = tuple[str, ...]  # the text of a paragraph, its bold part and so on, its side, its list


def _dress(old: list[Look], new: list[Look]) -> Iterable[tuple[str, Any, Any]]:
    for n, what in enumerate((*MARKS, "alignment", "the lists"), 1):
        yield what, [(p[0], p[n]) for p in old], [(p[0], p[n]) for p in new]


def _bare(text: str) -> str:
    return "".join(text.split())


def _word_looks(body: Any) -> Iterable[Look]:
    def chain(style: Any) -> Iterable[Any]:
        while style is not None:
            yield style
            style = style.base_style

    def first(values: Iterable[Any]) -> Any:
        return next((v for v in values if v is not None), None)

    formats: dict[tuple[str, str], str] = {}  # (number of a list, level): "bullet", "decimal" ...
    if any(r.reltype.endswith("/numbering") for r in body.part.rels.values()):
        numbering = body.part.numbering_part.element
        kinds = {
            (a.get(qn("w:abstractNumId")), lvl.get(qn("w:ilvl"))): fmt.get(qn("w:val"))
            for a in numbering.iter(qn("w:abstractNum"))
            for lvl in a.iter(qn("w:lvl"))
            for fmt in lvl.iter(qn("w:numFmt"))
        }
        for num in numbering.iter(qn("w:num")):
            of = num.find(qn("w:abstractNumId")).get(qn("w:val"))
            formats |= {
                (num.get(qn("w:numId")), lvl): f for (a, lvl), f in kinds.items() if a == of
            }
    for element in body.element.body.iter(qn("w:p")):
        p = Paragraph(element, body)
        styles = list(chain(p.style))
        parts = dict.fromkeys(MARKS, "")
        text = ""
        for r in element.iter(qn("w:r")):
            run = Run(r, p)
            text += run.text
            linked = r.getparent().tag == qn("w:hyperlink")
            fonts = [run.font, *(s.font for s in (*chain(run.style), *styles))]
            for mark in MARKS:
                if not (mark == "underline" and linked) and first(getattr(f, mark) for f in fonts):
                    parts[mark] += run.text
        if not text.strip():
            continue
        side = first(e.find(f"{qn('w:pPr')}/{qn('w:jc')}")
                     for e in (element, *(s.element for s in styles)))  # fmt: skip
        listed = first(
            e.find(f"{qn('w:pPr')}/{qn('w:numPr')}")
            for e in (element, *(s.element for s in styles))
        )
        kind = ""
        if listed is not None:
            number, level = (listed.find(qn(t)) for t in ("w:numId", "w:ilvl"))
            of = "0" if number is None else number.get(qn("w:val"))
            at = "0" if level is None else level.get(qn("w:val"))
            fmt = formats.get((of, at), "")
            if of != "0":
                kind = f"{'bullet' if fmt == 'bullet' else 'number'} {at}"
        aligned = SIDES.get(side.get(qn("w:val")) if side is not None else "", "START")
        yield (_bare(text), *(_bare(parts[m]) for m in MARKS), aligned, kind)


def _google_looks(doc: Json) -> Iterable[Look]:
    keys = dict(zip(MARKS, ("bold", "italic", "underline", "strikethrough"), strict=True))
    for tab in gdoc._tabs(doc.get("tabs", [])):
        inside = tab.get("documentTab", {})
        named = {
            s.get("namedStyleType"): s for s in inside.get("namedStyles", {}).get("styles", [])
        }
        for p in _paragraphs(inside.get("body", {}).get("content", [])):
            style = p.get("paragraphStyle", {})
            above = [named.get(k, {}) for k in (style.get("namedStyleType"), "NORMAL_TEXT")]
            parts = dict.fromkeys(MARKS, "")
            runs = [e["textRun"] for e in p.get("elements", []) if "textRun" in e]
            text = "".join(r.get("content", "") for r in runs)
            for r in runs:
                own = r.get("textStyle", {})
                looks = [own, *(s.get("textStyle", {}) for s in above)]
                for mark, key in keys.items():
                    if not (mark == "underline" and "link" in own) and next(
                        (s[key] for s in looks if key in s), False
                    ):
                        parts[mark] += r.get("content", "")
            if not text.strip():
                continue
            sides = [style, *(s.get("paragraphStyle", {}) for s in above)]
            side = next((s["alignment"] for s in sides if s.get("alignment")), "START")
            kind = ""
            if "bullet" in p:
                level = p["bullet"].get("nestingLevel", 0)
                levels = inside.get("lists", {}).get(p["bullet"].get("listId"), {}).get(
                    "listProperties", {}).get("nestingLevels", [])  # fmt: skip
                glyph = levels[level].get("glyphSymbol") if level < len(levels) else ""
                kind = f"{'bullet' if glyph else 'number'} {level}"
            yield (_bare(text), *(_bare(parts[m]) for m in MARKS), side, kind)


def _paragraphs(content: list[Json]) -> Iterable[Json]:
    for element in content:
        if "paragraph" in element:
            yield element["paragraph"]
        for row in element.get("table", {}).get("tableRows", []):
            for cell in row.get("tableCells", []):
                yield from _paragraphs(cell.get("content", []))


def _links(thing: Any) -> Iterable[str]:
    if isinstance(thing, dict):
        if isinstance(thing.get("link"), dict) and thing["link"].get("url"):
            yield thing["link"]["url"].rstrip("/")
        for value in thing.values():
            yield from _links(value)
    elif isinstance(thing, list):
        for value in thing:
            yield from _links(value)


def _sheet(data: bytes, new: Book) -> list[str]:
    shown_ = openpyxl.load_workbook(BytesIO(data), data_only=True)
    typed = openpyxl.load_workbook(BytesIO(data))
    said: dict[str, None] = {}
    if [t.title for t in shown_.worksheets] != list(new.names.values()):
        return ["the tabs"]
    ids = {title: tab for tab, title in new.names.items()}
    left = {at for at, cell in new.cells.items() if cell.get("effectiveValue")}
    for tab in shown_.worksheets:
        for cell in tab._cells.values():
            at = (ids[tab.title], cell.row - 1, cell.column - 1)
            made = new.cells.get(at, {})
            formula = typed[tab.title]._cells[cell.row, cell.column]
            if (getattr(formula, "data_type", "") == "f") != (
                "formulaValue" in made.get("userEnteredValue", {})
            ):
                said["the formulas"] = None
            written = made.get("userEnteredValue", {}).get("formulaValue")
            if written and _formula(formula.value) != _formula(written):
                said["the formulas"] = None
            if cell.value is not None:
                said |= dict.fromkeys(_cell_looks(formula, made))
            elif not _same_color("cell color", _fill(formula), Book.value("cell color", made)):
                said["cell color"] = None
            if not _same_value(cell.value, made.get("effectiveValue", {})):
                said["the values of cells"] = None
            if cell.value is not None and (cell.font.name, cell.font.sz) != _font(made):
                said["font"] = None
            left.discard(at)
        merged = {(r.min_row - 1, r.min_col - 1, r.max_row, r.max_col) for r in tab.merged_cells}
        (of,) = (r for r in new.rest if r[1] == tab.title)
        now = of[4]
        pane = tab.sheet_view.pane
        frozen = pane is not None and pane.state == "frozen"
        held = [int(pane.ySplit or 0), int(pane.xSplit or 0)] if frozen else [0, 0]
        if held != of[5:7]:
            said["the frozen rows or columns"] = None
        if merged != {(m.get("startRowIndex", 0), m.get("startColumnIndex", 0), m["endRowIndex"],
                       m["endColumnIndex"]) for m in now}:  # fmt: skip
            said["the merged cells"] = None
    if left:
        said["the values of cells"] = None
    return list(said)


def _formula(text: Any) -> str:
    text = getattr(text, "text", text)  # an array formula
    return re.sub(r"_xlfn\.|_xlws\.|\s", "", str(text)).upper()


def _cell_looks(old: Any, new: Json) -> Iterable[str]:
    look = new.get("userEnteredFormat", {})
    text = look.get("textFormat", {})
    pairs = (("bold", old.font.b), ("italic", old.font.i), ("strikethrough", old.font.strike))
    if any(bool(text.get(key)) != bool(was) for key, was in pairs):
        yield "bold, italic or strikethrough"
    side = {"left": "LEFT", "center": "CENTER", "right": "RIGHT"}.get(old.alignment.horizontal)
    if side and look.get("horizontalAlignment") != side:
        yield "alignment"
    if not _same_color("text color", old.font.color, Book.value("text color", new)):
        yield "text color"
    if not _same_color("cell color", _fill(old), Book.value("cell color", new)):
        yield "cell color"
    pattern = look.get("numberFormat", {})
    if isinstance(old.value, str) and not str(old.value).startswith("="):
        return
    was, now = old.number_format, pattern.get("pattern", "")
    if is_date_format(was) != str(pattern.get("type", "")).startswith(("DATE", "TIME")):
        yield "the number formats"
    elif is_date_format(was):
        # Excel shows some formats in the order of the reader's country.
        if now and was != "mm-dd-yy" and "[$-F" not in was and _order(was) != _order(now):
            yield "the number formats"
    elif _digits(was) != _digits(now):
        yield "the number formats"


def _fill(cell: Any) -> Any:
    return cell.fill.fgColor if cell.fill.fill_type == "solid" else None


def _same_color(what: str, was: Any, now: str | None) -> bool:
    """A color of the theme can come out as any color, but not as none."""
    plain, own = ("#000000", 1) if what == "text color" else ("#ffffff", 0)
    now = now or plain
    if was is None or was.type == "auto":
        return now == plain
    if was.type == "theme":
        return (now == plain) == (was.theme == own and not was.tint)
    if was.type == "indexed":
        given = COLOR_INDEX[was.indexed] if was.indexed < len(COLOR_INDEX) else plain
        return now == f"#{given[-6:].lower()}"
    return now == (_color(was) or plain)


def _order(pattern: str) -> str:
    """dd/mm/yyyy as "dmy"."""
    bare = re.sub(r'"[^"]*"|\\.|\[\$[^\]]*\]|am/pm|a/p', "", pattern.partition(";")[0].lower())
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^dmyhs]", "", bare))


def _digits(pattern: str) -> tuple[int, bool, bool, str]:
    """Decimals, percent, a mark for thousands, and the currency."""
    first = re.sub(r"\[\$([^\]-]*)[^\]]*\]", r"\1", pattern.partition(";")[0])
    found = re.search(r"\.(0+)", first)
    money = "".join(c for c in first if unicodedata.category(c) == "Sc")
    return len(found[1]) if found else 0, "%" in first, bool(re.search("[#0?],[#0?]", first)), money


def _font(cell: Json) -> tuple[str | None, float | None]:
    look = cell.get("effectiveFormat", {}).get("textFormat", {})
    return look.get("fontFamily"), look.get("fontSize")


def _same_value(old: Any, new: Json) -> bool:
    if old is None or old == "":
        return not new or new.get("stringValue") == ""
    if isinstance(old, bool):
        return new.get("boolValue") is old
    if isinstance(old, (datetime.datetime, datetime.date, datetime.time, datetime.timedelta)):
        old = to_excel(old)
    if isinstance(old, (int, float)):
        return "numberValue" in new and math.isclose(old, new["numberValue"], abs_tol=1e-9)
    if str(old).startswith("#") and "errorValue" in new:
        return True
    return bool(new.get("stringValue") == str(old))


def spots(facts: Texts, check: str, value: str, wanted: str) -> list[Spot]:
    """Where a value is in an Office file. It is changed in the Google file, so there are no
    positions yet: the same paragraph has to be found there again."""
    if check not in TEXT_CHECKS:
        count = facts.counts[check][value] if check in facts.counts else 1
        return [Spot("everywhere in the file", value, wanted, count=count,
                     content=f"{check}: {value}")]  # fmt: skip
    found = []
    for where, text in facts.texts:
        places = instances(check, value, wanted, text)
        for n, (start, changes, key) in enumerate(places, 1):
            here = nth(where, n, len(places))
            if changes:
                found.append(Spot(here, *shown(text, changes), content=key))
            else:
                found.append(Spot(here, clipped(text, start), "", (), UNSURE, content=key))
    return found
