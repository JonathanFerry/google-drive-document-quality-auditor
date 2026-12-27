"""The readers, on files from other programs, on awkward files and on hostile ones."""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

import docx
import openpyxl
import pptx
import pytest
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import Font, PatternFill
from pptx.dml.color import RGBColor as SlideColor
from pptx.util import Inches

from drivenorm.facts import FileFacts
from drivenorm.readers import gdoc, gsheet, gslides, local
from drivenorm.readers.local import Unreadable, read_office, read_path
from drivenorm.text import scan_text
from tests.support import doc_json

SCALE = ColorScaleRule("min", None, "FFFFFFFF", "max", None, "FF00FF00")
DATA = Path(__file__).parent / "data"
W = nsdecls("w")


def text_facts(text):
    facts = FileFacts("x", "x", "doc", "Google Doc")
    scan_text(facts, text, "p")
    return {k: dict(v) for k, v in facts.counts.items()}


def counts(facts):
    return {k: dict(v) for k, v in facts.counts.items() if not k.startswith("name")}


def office(document, fmt="Word", max_rows=100):
    kind = {"Word": "doc", "Excel": "sheet", "PowerPoint": "slide"}[fmt]
    out = BytesIO()
    document.save(out)
    return read_office(out.getvalue(), FileFacts("x", "File", kind, fmt), max_rows)


# --- characters ---


@pytest.mark.parametrize(
    ("text", "hyphens"),
    [
        ("a - b", 1),
        ("pages 3-5", 1),
        ("9:30-10:45", 1),
        ("a well-known mother-in-law", 0),
        ("2026-01-31", 0),
        ("555-010-9999", 0),
        ("it was -5 outside", 0),
        ("SKU A-12-B", 0),
        ("https://example.test/a-1-2", 0),
        ("- a typed bullet", 0),
    ],
)
def test_only_a_hyphen_used_as_a_dash_says_something_about_dashes(text, hyphens):
    assert text_facts(text).get("dash", {}).get("hyphen", 0) == hyphens


def test_feet_and_inches_are_not_quotes():
    assert text_facts("She is 5' 6\" tall") == {}
    assert text_facts("the \"5th\" door, 'open'") == {"quotes": {"straight": 4}}


# --- files that LibreOffice wrote ---


def test_a_word_file_from_libreoffice():
    facts = counts(read_path(DATA / "doc.docx", 100))
    first = len("The gate was closed\u2014use the bridge.")
    body = first + len("Bring a map" + "A paper one" + "[TBD]" + 'Page "one"')
    assert facts == {
        "font": {"Calibri": len("Field report"), "Georgia": body, "Verdana": 23},
        "body text size": {"12 pt": body, "9 pt": 23},
        "dash": {"em dash": 1},
        "quotes": {"curly": 2, "straight": 2},
        "text color": {"#c00000": 23},
        "bullet": {"level 1: ●": 1, "level 2: ●": 1},
        "placeholder": {"[TBD]": 1},
        "line spacing": facts["line spacing"],  # LibreOffice writes its own for some
    }
    assert facts["line spacing"]["1.5"] >= 3


def test_an_excel_file_from_libreoffice():
    assert counts(read_path(DATA / "sheet.xlsx", 100)) == {
        "font": {"Georgia": 8, "Verdana": 1},
        "text size": {"12 pt": 8, "9 pt": 1},
        "row height": {"20 px": 3},
        "dash": {"en dash": 1},  # not the minus of -5, nor the hyphens of a date
        "cell color": {"#ffff00": 1},
        "text color": {"#c00000": 1},
        "error cell": {"#DIV/0!": 1},
    }


def test_a_powerpoint_file_from_libreoffice():
    assert counts(read_path(DATA / "deck.pptx", 100)) == {
        "font": {"Calibri": len("The \u201cplan\u201dDrink"), "Verdana": 14},
        "quotes": {"curly": 2},
        "dash": {"em dash": 1},
        "bullet": {"level 1: •": 1, "level 2: –": 1},
    }


# --- the same content as a Google file and as an Office file ---

TEXTS = [
    "Gate closed\u2014wait.",
    "Say \u201cyes\u201d or 'no'.",
    "See 3-5 [TBU]",
    "Trail\u00a0end",
]


def test_a_document_gives_the_same_facts_in_both_formats():
    google = gdoc.read(doc_json(*TEXTS), FileFacts("x", "File", "doc", "Google Doc"))
    d = docx.Document()
    normal = d.styles["Normal"]
    normal.font.name, normal.font.size = "Georgia", Pt(12)
    normal.paragraph_format.line_spacing = 1.15
    for text in TEXTS:
        d.add_paragraph(text)
    there = counts(google)
    del there["tab name"]  # Word has no tabs
    assert there == counts(office(d))


def test_a_spreadsheet_gives_the_same_facts_in_both_formats():
    def cell(text):
        style = {"textFormat": {"fontFamily": "Lora", "fontSize": 11}}
        value = {"numberValue": -5} if text == "-5" else {}
        return {"formattedValue": text, "effectiveFormat": style, "effectiveValue": value}

    book = openpyxl.Workbook()
    values = [*TEXTS, "-5"]
    for text in values:
        book.active.append([-5 if text == "-5" else text])
    for (c,) in book.active.iter_rows():
        c.font = Font(name="Lora", size=11)
    grid = {"rowCount": 5, "columnCount": 1}
    sheet = {"sheets": [{"properties": {"title": "Sheet", "gridProperties": grid}}]}
    data = {
        "rowData": [{"values": [cell(t)]} for t in values],
        "rowMetadata": [{"pixelSize": 20}] * 5,
    }
    google = gsheet.read(sheet, {"Sheet": data}, FileFacts("x", "x", "sheet", "Google Sheet"), 9)
    assert counts(google) == counts(office(book, "Excel"))


def test_slides_give_the_same_facts_in_both_formats():
    row = []
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    frame = slide.shapes.add_textbox(0, 0, Inches(4), Inches(4)).text_frame
    for n, text in enumerate(TEXTS):
        style = {"fontFamily": "Lora"}
        row += [{"paragraphMarker": {}}, {"textRun": {"content": text + "\n", "style": style}}]
        paragraph = frame.paragraphs[0] if n == 0 else frame.add_paragraph()
        run = paragraph.add_run()
        run.text, run.font.name = text, "Lora"
    google = gslides.read(
        {"slides": [{"pageElements": [{"shape": {"text": {"textElements": row}}}]}]},
        FileFacts("x", "x", "slide", "Google Slides"),
    )
    assert counts(google) == counts(office(deck, "PowerPoint"))


# --- Word: text in places that are easy to miss ---


def paragraph(inner):
    return parse_xml(f"<w:p {W}>{inner}</w:p>")


def run_xml(text, properties=""):
    return f"<w:r><w:rPr>{properties}</w:rPr><w:t>{text}</w:t></w:r>"


def add(d, inner):
    d.element.body.insert(0, paragraph(inner))


def test_word_insertions_count_and_deletions_do_not():
    d = docx.Document()
    gone = '<w:r><w:delText xml:space="preserve">b\u2014c</w:delText></w:r>'
    add(d, f'<w:ins w:id="1">{run_xml("[TBD]")}</w:ins><w:del w:id="2">{gone}</w:del>')
    found = counts(office(d))
    assert found["placeholder"] == {"[TBD]": 1} and "dash" not in found


def test_word_content_controls_and_text_boxes_are_read_once():
    d = docx.Document()
    add(d, f"<w:sdt><w:sdtContent>{run_xml('[TBI]')}</w:sdtContent></w:sdt>")
    box = f"<w:txbxContent><w:p>{run_xml('[TBU]')}</w:p></w:txbxContent>"
    mc = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
    add(d, f"{run_xml('outside')}<w:r><mc:AlternateContent {mc}><mc:Choice>{box}</mc:Choice>"
           f"<mc:Fallback>{box}</mc:Fallback></mc:AlternateContent></w:r>")  # fmt: skip
    found = counts(office(d))
    assert found["placeholder"] == {"[TBI]": 1, "[TBU]": 1}
    assert sum(found["font"].values()) == len("outside[TBI][TBU]")


def test_word_headers_count_only_when_they_are_used():
    d = docx.Document()
    section = d.sections[0]
    section.header.paragraphs[0].text = "[TBD]"
    section.first_page_header.paragraphs[0].text = "[TBI]"
    section.even_page_footer.paragraphs[0].text = "[TBU]"
    assert counts(office(d))["placeholder"] == {"[TBD]": 1}
    section.different_first_page_header_footer = True
    d.settings.odd_and_even_pages_header_footer = True
    assert counts(office(d))["placeholder"] == {"[TBD]": 1, "[TBI]": 1, "[TBU]": 1}


def test_word_footnotes():
    d = docx.Document()
    kind = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"
    note = f"<w:footnote><w:p>{run_xml('[TBD]')}</w:p></w:footnote>"
    blob = f"<w:footnotes {W}>{note}</w:footnotes>"
    part = docx.opc.part.Part(
        docx.opc.packuri.PackURI("/word/footnotes.xml"),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
        blob.encode(),
        d.part.package,
    )
    d.part.relate_to(part, kind)
    facts = office(d)
    assert facts.examples["placeholder"]["[TBD]"][0] == "footnote"


def test_word_links_highlights_and_theme_colors():
    d = docx.Document()
    mark = '<w:highlight w:val="yellow"/>'
    blue = '<w:color w:val="1155CC"/>'
    add(d, f"<w:hyperlink>{run_xml('link', blue)}</w:hyperlink>")
    add(d, f"<w:hyperlink>{run_xml('bare')}</w:hyperlink>{run_xml('hot', mark)}")
    add(d, run_xml("theme", '<w:color w:val="FF0000" w:themeColor="accent1"/>'))
    add(d, run_xml("none", '<w:highlight w:val="none"/><w:color w:val="auto"/>'))
    found = counts(office(d))
    assert found["link color"] == {"#1155cc": 1, "no color set": 1}
    assert found["highlight color"] == {"#ffff00": 3}
    assert "text color" not in found


def test_word_fonts_come_from_the_nearest_place():
    d = docx.Document()
    d.styles["Normal"].font.name = "Lora"
    quote = d.styles["Quote"]
    quote.font.name = "Oswald"
    d.add_paragraph("aa", style="Quote")
    strong = d.styles["Strong"]
    strong.font.name = "Arial"
    d.add_paragraph("bb", style="Quote").add_run("ccc", style="Strong")
    d.add_heading("dddd", 1)
    found = counts(office(d))
    assert found["font"] == {"Oswald": 4, "Arial": 3, "Calibri": 4}
    assert len(found["body text size"]) == 1  # the heading is not body text


def test_word_long_headings_exact_spacing_and_plain_defaults():
    d = docx.Document()
    d.add_heading("x" * 201, 2)
    d.add_paragraph("tight").paragraph_format.line_spacing = Pt(14)
    found = counts(office(d))
    assert found["long heading"] == {"over 200 characters": 1}
    assert found["line spacing"] == {"exactly 14 pt": 1}

    d = docx.Document()
    d.styles.element.remove(d.styles.element.find(qn("w:docDefaults")))
    d.add_paragraph("bare")
    found = counts(office(d))
    assert found["font"] == {"Times New Roman": 4} and found["body text size"] == {"10 pt": 4}


def test_word_styles_in_a_circle_and_bullets_without_a_symbol():
    d = docx.Document()
    a, b = d.styles["Quote"], d.styles["Normal"]
    b.base_style, a.base_style = a, b
    d.add_paragraph("round", style="Quote")
    numbered = d.add_paragraph("one", style="List Number")
    assert numbered.text == "one"
    found = counts(office(d))
    assert "bullet" not in found


def test_word_without_a_numbering_part():
    d = docx.Document()
    for rid, rel in list(d.part.rels.items()):
        if rel.reltype.endswith("/numbering"):
            del d.part.rels[rid]
    d.add_paragraph("plain")
    assert "bullet" not in counts(office(d))


# --- Excel and PowerPoint ---


def test_one_stray_cell_does_not_make_a_huge_sheet():
    book = openpyxl.Workbook()
    book.active["A1"] = "a"
    book.active["XFD1048576"] = "far away"
    facts = office(book, "Excel", max_rows=2_000_000)
    assert sum(facts.counts["font"].values()) == 2 and not facts.partial
    facts = office(book, "Excel", max_rows=10)
    assert sum(facts.counts["font"].values()) == 1
    assert facts.notes == ["Tab 'Sheet': only the first 10 of 1,048,576 rows were read"]


def test_excel_notes_merged_cells_and_conditional_colors():
    book = openpyxl.Workbook()
    tab = book.active
    tab["A1"] = "wide"
    tab.merge_cells("A1:C1")
    tab["A1"].comment = Comment("Imported from Microsoft Excel", "x")
    tab["A2"].fill = PatternFill("solid", fgColor="FF00FF00")
    red = PatternFill(bgColor="FFFF0000")
    tab.conditional_formatting.add("A1:A9", CellIsRule(operator="equal", formula=["1"], fill=red))
    tab.conditional_formatting.add(
        "B1:B9", ColorScaleRule("min", None, "FFFFFFFF", "max", None, "FF00FF00")
    )
    found = counts(office(book, "Excel"))
    assert found["import note"] == {"note from the Excel import": 1}
    assert found["conditional formatting color"] == {"#ff0000": 1}
    assert found["cell color"] == {"#00ff00": 1}
    assert found["font"] == {"Calibri": 1} and found["font of empty cells"] == {"Calibri": 1}


def test_powerpoint_groups_links_marks_and_smart_art():
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    frame = slide.shapes.add_textbox(0, 0, 9, 9).text_frame
    run = frame.paragraphs[0].add_run()
    run.text = "go"
    run.hyperlink.address = "https://example.test/"
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    second = frame.add_paragraph().add_run()
    second.text = "hot"
    second.font.color.rgb = SlideColor(1, 2, 3)
    mark = parse_xml(f'<a:highlight xmlns:a="{a}"><a:srgbClr val="FFFF00"/></a:highlight>')
    second._r.rPr.append(mark)
    third = frame.add_paragraph()
    third.text = "tick"
    symbol = f'<a:pPr xmlns:a="{a}"><a:buFont typeface="Wingdings"/><a:buChar char="ü"/></a:pPr>'
    third._p.insert(0, parse_xml(symbol))
    fourth = frame.add_paragraph()
    fourth.text = "one"
    fourth._p.insert(
        0, parse_xml(f'<a:pPr xmlns:a="{a}"><a:buAutoNum type="arabicPeriod"/></a:pPr>')
    )
    table = slide.shapes.add_table(1, 2, 0, 0, 9, 9).table
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(0, 0).text = "x"
    frame_xml = slide.shapes[-1]._element
    art = parse_xml(
        '<d:relIds xmlns:d="http://schemas.openxmlformats.org/drawingml/2006/diagram"/>'
    )
    copy = parse_xml(docx.oxml.xmlchemy.serialize_for_reading(frame_xml).encode())
    data = copy.find(f".//{{{a}}}graphicData")
    data.set("uri", "http://schemas.openxmlformats.org/drawingml/2006/diagram")
    for child in list(data):
        data.remove(child)
    data.append(art)
    slide.shapes._spTree.append(pptx.oxml.parse_xml(docx.oxml.xmlchemy.serialize_for_reading(copy)))
    facts = office(deck, "PowerPoint")
    found = counts(facts)
    assert found["link color"] == {"no color set": 1}
    assert found["text color"] == {"#010203": 3}
    assert found["highlight color"] == {"#ffff00": 3}
    assert found["bullet"] == {"level 1: ✓": 1}
    assert facts.notes == ["Slide 1: the text of a SmartArt drawing was not read"]


# --- hostile and broken files ---


def archive(files):
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def refused(data, tmp_path, name="a.docx"):
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(Unreadable) as caught:
        read_path(path, 10)
    return str(caught.value)


def test_a_zip_bomb_is_not_unpacked(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "MAX_UNPACKED", 1_000_000)
    bomb = archive({"word/document.xml": b"0" * 1_000_001})
    assert len(bomb) < 5000
    assert "unpacks to far more" in refused(bomb, tmp_path)
    monkeypatch.setattr(local, "MAX_PARTS", 3)
    assert "unpacks to far more" in refused(archive({f"{n}": b"" for n in range(4)}), tmp_path)


def rewritten(name, old, new):
    """A fixture with part of its XML replaced."""
    with zipfile.ZipFile(DATA / name) as z:
        files = {i.filename: z.read(i) for i in z.infolist()}
    part = {"doc.docx": "word/document.xml", "sheet.xlsx": "xl/sharedStrings.xml",
            "deck.pptx": "ppt/slides/slide1.xml"}[name]  # fmt: skip
    assert old in files[part]
    files[part] = files[part].replace(old, new, 1)
    return archive(files)


@pytest.mark.parametrize("name", ["doc.docx", "sheet.xlsx", "deck.pptx"])
@pytest.mark.parametrize("kind", ["bomb", "file"])
def test_xml_entities_neither_grow_nor_read_other_files(tmp_path, name, kind):
    secret = tmp_path / "secret.txt"
    secret.write_text("[TBD]" * 3, "utf-8")
    if kind == "bomb":
        levels = "".join(f'<!ENTITY e{n} "{f"&e{n - 1};" * 10}">' for n in range(1, 10))
        entities = f'<!ENTITY e0 "[TBD]">{levels}<!ENTITY x "&e9;">'
    else:
        entities = f'<!ENTITY x SYSTEM "{secret.as_uri()}">'
    head = b"?>"
    data = rewritten(name, head, head + f"<!DOCTYPE a [{entities}]>".encode())
    text = {"doc.docx": b"Bring a map", "sheet.xlsx": b"Tent", "deck.pptx": b"Drink"}[name]
    with zipfile.ZipFile(BytesIO(data)) as z:
        files = {i.filename: z.read(i) for i in z.infolist()}
    files = {k: v.replace(text, b"&x;") if b"<!DOCTYPE" in v else v for k, v in files.items()}
    path = tmp_path / name
    path.write_bytes(archive(files))
    try:
        found = read_path(path, 10).counts.get("placeholder", {}).get("[TBD]", 0)
    except Unreadable:
        found = 0
    assert found <= 1  # the Word fixture has one of its own


def test_old_locked_empty_and_mislabeled_files(tmp_path):
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600  # .doc, and .docx with a password
    assert "protected by a password" in refused(ole, tmp_path)
    assert "not an Office file" in refused(b"", tmp_path)
    assert "could not be read" in refused(archive({"a": b"b"}), tmp_path)
    assert "could not be read" in refused((DATA / "doc.docx").read_bytes(), tmp_path, "a.xlsx")


def test_a_file_beyond_the_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "MAX_BYTES", 10)
    assert "larger than" in refused(b"0" * 11, tmp_path)


def test_a_local_file_does_not_give_away_its_folder(tmp_path):
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "x.docx").write_bytes((DATA / "doc.docx").read_bytes())
    (tmp_path / "y.docx").write_bytes((DATA / "doc.docx").read_bytes())
    one, same, other = (read_path(tmp_path / p, 9) for p in ("a/x.docx", "b/x.docx", "y.docx"))
    assert one.file_id == same.file_id != other.file_id
    assert str(tmp_path) not in one.to_json()


# --- Google files ---


def test_a_google_doc_with_headers_footnotes_and_a_bare_look():
    def content(text, **style):
        run = {"textRun": {"content": text + "\n", "textStyle": style}}
        rule = {"horizontalRule": {}}
        return [{"paragraph": {"elements": [run, rule]}}, {"sectionBreak": {}}]

    red = {"color": {"rgbColor": {"red": 1}}}
    tab = {
        "body": {"content": content("plain", foregroundColor=red) + content("  ")},
        "headers": {"h": {"content": content("[TBD]", backgroundColor=red)}},
        "footers": {"f": {"content": content("[TBI]")}},
        "footnotes": {"n": {"content": content("[TBU]")}},
    }
    doc = {"tabs": [{"tabProperties": {"title": "Notes"}, "documentTab": tab}]}
    facts = gdoc.read(doc, FileFacts("x", "x", "doc", "Google Doc"))
    assert facts.counts["placeholder"] == {"[TBD]": 1, "[TBI]": 1, "[TBU]": 1}
    assert facts.counts["font"] == {"Arial": 20}
    assert facts.counts["text color"] == {"#ff0000": 5}
    assert facts.counts["highlight color"] == {"#ff0000": 5}


def test_a_google_sheet_with_a_chart_tab_notes_and_no_formats():
    book = {
        "sheets": [
            {"properties": {"title": "Chart", "sheetType": "OBJECT"}},
            {
                "properties": {"title": "T", "gridProperties": {"rowCount": 2, "columnCount": 1}},
                "conditionalFormats": [{"gradientRule": {}}],
            },
        ]
    }
    note = {"note": "Imported from Microsoft Excel"}
    data = {"rowData": [{"values": [{**note, "formattedValue": "yes"}]}, {}]}
    facts = gsheet.read(book, {"T": data}, FileFacts("x", "x", "sheet", "Google Sheet"), 9)
    assert facts.counts["import note"].total() == 1
    assert facts.counts["font"] == {"Arial": 1}
    assert "conditional formatting color" not in facts.counts
    assert facts.counts["unused grid"] == {"empty rows": 1}
