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
import zipfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

import docx
import openpyxl
from docx.oxml.ns import qn
from lxml import etree
from openpyxl.utils.datetime import to_excel

from drivenorm.drive import FORMATS, GOOGLE_SHEET, OFFICE, Json
from drivenorm.facts import FileFacts
from drivenorm.normalize.book import Book
from drivenorm.normalize.models import Spot, clipped, shown
from drivenorm.normalize.words import TEXT_CHECKS, replacements
from drivenorm.readers import gdoc, gslides
from drivenorm.readers.local import read_office

TARGETS = {
    OFFICE + "wordprocessingml.document": "application/vnd.google-apps.document",
    OFFICE + "spreadsheetml.sheet": GOOGLE_SHEET,
    OFFICE + "presentationml.presentation": "application/vnd.google-apps.presentation",
}
# Every other part of an Office file is a reason to leave it alone.
_COMMON = (r"\[Content_Types\]\.xml|.*\.rels|docProps/.*\.(xml|jpeg|jpg|png|emf|wmf)|"
           r"customXml/.*\.xml")  # fmt: skip
PARTS = {
    "Word": rf"{_COMMON}|word/(document|styles|stylesWithEffects|settings|webSettings|fontTable|"
    r"numbering|footnotes|endnotes|(header|footer)\d*|theme/theme\d*)\.xml",
    "Excel": rf"{_COMMON}|xl/(workbook|styles|sharedStrings|calcChain|worksheets/sheet\d+|"
    r"theme/theme\d*)\.xml",
    "PowerPoint": rf"{_COMMON}|ppt/(presentation|presProps|viewProps|tableStyles|"
    r"slides/slide\d+|slideLayouts/slideLayout\d+|slideMasters/slideMaster\d+|"
    r"notesMasters/notesMaster\d+|handoutMasters/handoutMaster\d+|theme/theme\d+)\.xml|"
    r"ppt/printerSettings/.*",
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
        "definedName": "named areas",
    },
    "PowerPoint": {
        "timing": "animations", "transition": "slide transitions", "pic": "pictures",
        "graphicFrame": "tables or charts", "oMath": "equations", "videoFile": "video",
        "AlternateContent": "newer PowerPoint features",
    },
}  # fmt: skip
ALWAYS_LOST = (
    "The Google file gets a new link: links to the old file lead to the trash. Its creation date "
    "is new. The Word, Excel or PowerPoint file stays in Google's trash for 30 days, where you "
    "can restore it."
)
LOOKS = ("font", "body text size", "text size", "bullet", "highlight color")


@dataclass
class Texts(FileFacts):
    """Facts that also keep the text, for as long as the conversion takes."""

    texts: list[tuple[str, str]] = field(default_factory=list)

    def saw(self, where: str, text: str) -> None:
        if text.strip():
            self.texts.append((where, text))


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
                       and not r.get("Type", "").endswith("/hyperlink") for r in rels):  # fmt: skip
                    found["content from outside the file"] = None
            if name.endswith(".xml") and not name.startswith(("docProps", "customXml", "[")):
                root = etree.fromstring(archive.read(name), _parser())
                for element in root.iter(etree.Element):
                    tag = etree.QName(element).localname
                    if tag == "cols" and int(element.get(qn("w:num"), "1")) < 2:
                        continue
                    if tag in elements and (len(element) or element.attrib or element.text):
                        # Every slide master may hold pictures; only slides are the person's.
                        if "slideLayouts" in name or "Masters" in name:
                            continue
                        found[elements[tag]] = None
    return list(found)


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
    if facts.kind == "doc":
        said += [what for what, a, b in _structure(data, new) if a != b]
    elif len(new.get("slides", [])) != _slides(data):
        said.append("the number of slides")
    return said


def _slides(data: bytes) -> int:
    with zipfile.ZipFile(BytesIO(data)) as archive:
        return sum(bool(re.fullmatch(r"ppt/slides/slide\d+\.xml", n)) for n in archive.namelist())


def _structure(data: bytes, doc: Json) -> list[tuple[str, Any, Any]]:
    body = docx.Document(BytesIO(data))
    grid = [(len(t.rows), len(t.columns)) for t in body.tables]
    links = {r.target_ref.rstrip("/") for r in body.part.rels.values()
             if r.reltype.endswith("/hyperlink")}  # fmt: skip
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
            ("the headings", outline, new_outline)]  # fmt: skip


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
            if not _same_value(cell.value, made.get("effectiveValue", {})):
                said["the values of cells"] = None
            if cell.value is not None and (cell.font.name, cell.font.sz) != _font(made):
                said["font"] = None
            left.discard(at)
        merged = {(r.min_row - 1, r.min_col - 1, r.max_row, r.max_col) for r in tab.merged_cells}
        (now,) = (r[4] for r in new.rest if r[1] == tab.title)
        if merged != {(m.get("startRowIndex", 0), m.get("startColumnIndex", 0), m["endRowIndex"],
                       m["endColumnIndex"]) for m in now}:  # fmt: skip
            said["the merged cells"] = None
    if left:
        said["the values of cells"] = None
    return list(said)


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
        where = facts.examples.get(check, {}).get(value, ("", ""))[0]
        return [Spot(where, value, wanted, count=1, content=f"{check}: {value}")]
    found = []
    for where, text in facts.texts:
        sure, unsure = replacements(check, value, wanted, text)
        if sure and not unsure:
            now, then = shown(text, sure)
            found.append(Spot(where, now, then, count=len(sure), content=text))
        elif sure or unsure:
            why = "more than one replacement is possible here"
            found.append(Spot(where, clipped(text, 0), "", (), why, content=text))
    return found
