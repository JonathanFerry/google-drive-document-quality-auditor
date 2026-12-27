"""Made-up Drives and a made-up Word file, to show the reports without an account."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.compare import compare
from drivenorm.facts import FileFacts
from drivenorm.readers import gdoc
from drivenorm.readers.local import read_office
from drivenorm.report import describe_baseline, summary, to_text
from drivenorm.rules import Rules
from drivenorm.store import FACTS_VERSION, BaselineInfo, status_of
from drivenorm.text import scan_name
from drivenorm.wishes import understand

RULES = """\
Replace en dash with -
Use Georgia in Docs
Remove [TBD]
Files named "Packing List: *" belong in "Trips/Packing"
Make everything look nicer"""


def google_doc(paragraphs: list[str], font: str = "Georgia", size: float = 12) -> dict[str, Any]:
    """What documents.get returns for a plain document."""
    style = {"weightedFontFamily": {"fontFamily": font}, "fontSize": {"magnitude": size}}
    content = [
        {
            "paragraph": {
                "elements": [{"textRun": {"content": text + "\n", "textStyle": style}}],
                "paragraphStyle": {"namedStyleType": "NORMAL_TEXT", "lineSpacing": 115},
            }
        }
        for text in paragraphs
    ]
    body = {"body": {"content": content}}
    return {"tabs": [{"tabProperties": {"title": "Tab 1"}, "documentTab": body}]}


def doc_facts(name: str, folder: str, paragraphs: list[str], font: str = "Georgia") -> FileFacts:
    path = f"{folder}/{name}" if folder else name
    facts = FileFacts(f"demo:{path}", name, "doc", "Google Doc", path=path)
    scan_name(facts)
    return gdoc.read(google_doc(paragraphs, font), facts)


def demo_drive() -> list[FileFacts]:
    """40 tidy documents, apart from three that were missed."""
    said = "“Bring boots,” the guide said."
    files = [
        doc_facts(f"Field Notes #{n}", "Notes", [f"Day {n} - the river was high.", said])
        for n in range(1, 31)
        if n != 7
    ]
    files += [
        doc_facts(f"Packing List: Trip {place}", "Trips/Packing", ["Boots - two pairs.", said])
        for place in ("Alps", "Coast", "Delta", "Fens", "Moor", "Peaks", "Tarn", "Vale")
    ]
    files.append(doc_facts("Field Notes #7", "Notes", ["Day 7\u2014the river was low.", said]))
    files.append(doc_facts("Field Notes (31)", "Notes", ["Day 31 - home.", said], "Calibri"))
    files.append(doc_facts("Packing List: Trip Weald", "Notes", ["Boots - one pair.", said]))
    return files


def word_file() -> bytes:
    """A small Word document with the differences a friend's file tends to have."""
    document = docx.Document()
    normal = document.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    document.add_paragraph("The trail is closed\u2014take the bridge instead.")
    document.add_paragraph('The ranger said "wait here" and left.')
    document.add_paragraph("Meet at\u00a0noon. [TBD]")
    _bullet(document, document.add_paragraph("Bring a map"), "\uf0a7")
    out = BytesIO()
    document.save(out)
    return out.getvalue()


def _bullet(document: Any, paragraph: Any, glyph: str) -> None:
    """Give a paragraph its own bullet symbol, the way Word stores one."""
    numbering = document.part.numbering_part.element
    abstract = OxmlElement("w:abstractNum")
    abstract.set(qn("w:abstractNumId"), "900")
    level = OxmlElement("w:lvl")
    level.set(qn("w:ilvl"), "0")
    for tag, value in (("w:numFmt", "bullet"), ("w:lvlText", glyph)):
        child = OxmlElement(tag)
        child.set(qn("w:val"), value)
        level.append(child)
    abstract.append(level)
    numbering.insert(0, abstract)
    properties = paragraph._p.get_or_add_pPr().get_or_add_numPr()
    properties.get_or_add_ilvl().val = 0
    properties.get_or_add_numId().val = numbering.add_num(900).numId


def friends_file() -> FileFacts:
    name = "Packing List: Trip Fjord.docx"
    facts = FileFacts("demo:word", name, "doc", "Word", path=name, in_drive=False)
    return read_office(word_file(), facts, max_rows=5000)


def run_demo() -> None:
    drive, friend = demo_drive(), friends_file()
    learned = Baseline(Rules(), drive)
    print("1. First run: the baseline of a made-up Drive\n")
    print(describe_baseline(learned))
    print("\n\n2. A friend's Word file, compared with that baseline (no rules given)\n")
    print(to_text(compare(friend, learned)))
    print("\n\n3. The whole Drive, checked for what was missed\n")
    info = BaselineInfo("made-up", "2026-01-01", len(learned), 0, FACTS_VERSION, 5000)
    files = [status_of(f) for f in drive]
    audit = run_audit("made-up Drive", files, learned, info, max_rows=5000)
    print(to_text(audit.findings) + "\n\n" + summary(audit))
    print("\n\n4. Rules in the person's own words, which outrank the baseline\n")
    result = understand(RULES)
    for line, meaning in result.lines:
        print(f"  {line}\n    -> {meaning}")
    for line in result.unknown:
        print(f"  {line}\n    -> not understood, so not used")
    print("\n" + to_text(compare(friend, Baseline(result.rules, drive))))
