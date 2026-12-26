"""Everything runs offline on made-up files. No Google account is used."""

from __future__ import annotations

import csv
import inspect
import re
import stat
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pptx
import pytest
from googleapiclient.errors import HttpError
from openpyxl.styles import Font, PatternFill
from pptx.dml.color import RGBColor

import drivenorm
from drivenorm import cli, demo, drive, report
from drivenorm.baseline import Baseline
from drivenorm.colors import from_google
from drivenorm.compare import compare, duplicate_names, percent
from drivenorm.facts import FileFacts
from drivenorm.features import FEATURES
from drivenorm.readers import gdoc, gsheet, gslides
from drivenorm.readers.local import Unreadable, read_office, read_path
from drivenorm.rules import Rule, Rules, RulesError, parse_rules, to_toml
from drivenorm.store import Store
from drivenorm.text import scan_name, scan_text
from drivenorm.wishes import understand


def named(name: str, fmt: str = "Google Doc") -> dict:
    facts = FileFacts("x", name, "doc", fmt, path=name)
    scan_name(facts)
    return {k: list(v) for k, v in facts.counts.items()}


def found(facts: FileFacts, baseline: Baseline) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in compare(facts, baseline):
        out.setdefault(f.feature, []).append(f.found)
    return out


# --- text and names ---------------------------------------------------------


def test_text_checks_tell_similar_characters_apart():
    facts = FileFacts("x", "x", "doc", "Google Doc")
    scan_text(facts, 'a - b \u2014 c \u2013 d \u2212 e -> f => g\u00a0h [TBD] (TBI) "i" “j”', "p1")
    counts = {k: dict(v) for k, v in facts.counts.items()}
    assert counts["dash"] == {"hyphen": 1, "em dash": 1, "en dash": 1, "minus sign": 1}
    assert counts["arrow"] == {"typed ->": 1, "typed =>": 1}
    assert counts["hidden character"] == {"no-break space": 1}
    assert counts["placeholder"] == {"[TBD]": 1, "[TBI]": 1}
    assert counts["quotes"] == {"curly": 2, "straight": 2}


@pytest.mark.parametrize(
    ("name", "style"),
    [
        ("Notes: Week One", "Category: Title"),
        ("Report #12", "Title #1"),
        ("Report - 12", "Title - 1"),
        ("Report (12)", "Title (1)"),
        ("Report 12", "Title 1"),
        ("Notes: Report #2", "Category: Title #1"),
        ("Notes - Week One", "Category - Title"),
        ("Budget 2025", "Title"),
        ("Budget", "Title"),
    ],
)
def test_name_style(name, style):
    assert named(name)["name style"] == [style]


def test_office_extension_is_only_odd_on_a_google_file():
    assert "name extension" in named("Plan.docx")
    assert "name extension" not in named("Plan.docx", "Word")


def test_folder_survives_a_slash_in_the_file_name():
    facts = FileFacts("x", "Q1/Q2", "doc", "Google Doc", path="Work/Q1/Q2")
    assert facts.folder == "Work"


# --- readers ----------------------------------------------------------------


def test_google_color_with_missing_channels():
    assert from_google({"color": {"rgbColor": {}}}) == "#000000"
    assert from_google({"rgbColor": {"red": 1}}) == "#ff0000"
    assert from_google({"themeColor": "TEXT"}) is None
    assert from_google({}) is None


def test_google_doc_inherits_styles_and_reads_tables_tabs_and_bullets():
    def para(text, style="NORMAL_TEXT", own=None, **more):
        run = {"textRun": {"content": text + "\n", "textStyle": own or {}}}
        return {
            "paragraph": {"elements": [run], "paragraphStyle": {"namedStyleType": style}, **more}
        }

    levels = [{"glyphSymbol": "●"}, {"glyphSymbol": "▪"}, {"glyphType": "DECIMAL"}]
    tab = {
        "namedStyles": {
            "styles": [
                {"namedStyleType": "NORMAL_TEXT",
                 "textStyle": {"weightedFontFamily": {"fontFamily": "Lora"}}},
                {"namedStyleType": "HEADING_1",
                 "textStyle": {"weightedFontFamily": {"fontFamily": "Oswald"}}},
            ]
        },
        "lists": {"L": {"listProperties": {"nestingLevels": levels}}},
        "body": {
            "content": [
                para("abc"),
                para("Hi", "HEADING_1"),
                para("x" * 201, "HEADING_1"),
                para("item", bullet={"listId": "L", "nestingLevel": 1}),
                para("numbered", bullet={"listId": "L", "nestingLevel": 2}),
                para("link", own={"link": {"url": "u"}}),
                {"table": {"tableRows": [{"tableCells": [{"content": [para("a\u2014b")]}]}]}},
            ]
        },
    }  # fmt: skip
    child = {"tabProperties": {"title": "Two"}, "documentTab": {}}
    doc = {"tabs": [{"tabProperties": {"title": "One"}, "documentTab": tab, "childTabs": [child]}]}
    facts = gdoc.read(doc, FileFacts("x", "x", "doc", "Google Doc"))
    assert facts.counts["font"] == {"Lora": 3 + 4 + 8 + 4 + 3, "Oswald": 203}
    assert facts.counts["long heading"].total() == 1
    assert dict(facts.counts["bullet"]) == {"level 2: ▪": 1}
    assert facts.counts["dash"]["em dash"] == 1
    assert dict(facts.counts["link color"]) == {"no color set": 1}
    assert dict(facts.counts["tab name"]) == {"one of several": 2}


def cell(text, font="Lora", **more):
    return {"formattedValue": text, "effectiveFormat": {"textFormat": {"fontFamily": font}}, **more}


def test_google_sheet():
    box = {"dataValidation": {"condition": {"type": "BOOLEAN"}}}
    rows = [
        [cell("Done"), cell("Paid")],
        [cell("x"), cell("TRUE", **box)],
        [cell("X"), cell("FALSE", **box)],
        [cell("n"), cell("#REF!", effectiveValue={"errorValue": {"type": "REF"}})],
        [cell("y"), cell("", "Arial")],
    ]
    data = {
        "rowData": [{"values": r} for r in rows],
        "rowMetadata": [{"pixelSize": 21}] * 4 + [{"pixelSize": 40}],
    }
    pink = {"booleanRule": {"format": {"backgroundColorStyle": {"rgbColor": {"red": 1}}}}}
    grid = {"rowCount": 1000, "columnCount": 26}
    book = {
        "sheets": [
            {"properties": {"title": "T", "gridProperties": grid}, "conditionalFormats": [pink]}
        ]
    }
    facts = gsheet.read(book, {"T": data}, FileFacts("x", "x", "sheet", "Google Sheet"), 5000)
    assert dict(facts.counts["yes/no text"]) == {"N/X/Y": 4}  # not the real checkboxes
    assert dict(facts.counts["error cell"]) == {"#REF!": 1}
    assert dict(facts.counts["font of empty cells"]) == {"Arial": 1}
    assert dict(facts.counts["unused grid"]) == {"empty rows": 995, "empty columns": 24}
    assert dict(facts.counts["row height"]) == {"21 px": 4, "40 px": 1}
    assert dict(facts.counts["conditional formatting color"]) == {"#ff0000": 1}
    assert facts.examples["error cell"]["#REF!"][0] == "T!B4"


def test_a_long_tab_says_what_was_not_read():
    grid = {"rowCount": 9000, "columnCount": 1}
    book = {"sheets": [{"properties": {"title": "T", "gridProperties": grid}}]}
    data = {"rowData": [{"values": [cell("a")]}]}
    facts = gsheet.read(book, {"T": data}, FileFacts("x", "x", "sheet", "Google Sheet"), 5000)
    assert "first 5,000 of 9,000" in facts.notes[0]
    assert "unused grid" not in facts.counts


def test_word_file():
    facts = demo.friends_file()
    assert list(facts.counts["font"]) == ["Calibri"]
    assert list(facts.counts["body text size"]) == ["11 pt"]
    assert list(facts.counts["bullet"]) == ["level 1: ▪"]
    assert facts.counts["dash"]["em dash"] == 1


def test_excel_file(tmp_path):
    book = openpyxl.Workbook()
    tab = book.active
    tab.append(["Item", "Done"])
    for item in "abc":
        tab.append([item, "yes"])
    tab["A2"].font = Font(name="Verdana", size=9, color="FF123456")
    tab["A3"].fill = PatternFill("solid", fgColor="FF00B050")
    path = tmp_path / "list.xlsx"
    book.save(path)
    facts = read_path(path, 5000)
    assert facts.kind == "sheet" and not facts.in_drive
    assert facts.counts["font"]["Verdana"] == 1
    assert dict(facts.counts["text color"]) == {"#123456": 1}
    assert dict(facts.counts["cell color"]) == {"#00b050": 1}
    assert dict(facts.counts["yes/no text"]) == {"YES": 3}
    assert dict(facts.counts["row height"]) == {"20 px": 4}


def slide_text(*paragraphs, **shape):
    """Paragraphs as (text, style, bullet), the way the Slides API lists them."""
    row = []
    for text, style, bullet in paragraphs:
        row.append({"paragraphMarker": {"bullet": bullet} if bullet else {}})
        row.append({"textRun": {"content": text + "\n", "style": style}})
    return {"shape": {"text": {"textElements": row}, **shape}}


def test_google_slides_inherit_from_layout_and_master():
    def parent(name):
        return {"placeholder": {"type": "BODY", "parentObjectId": name}}

    second = {"nestingLevel": 1, "glyph": "○"}
    pink = {"opaqueColor": {"rgbColor": {"red": 1}}}
    theme = {"opaqueColor": {"themeColor": "DARK1"}}
    master = slide_text(
        ("", {"fontFamily": "Lora", "foregroundColor": pink}, {"glyph": "●"}),
        ("", {"fontFamily": "Oswald"}, second),
    )
    layout = slide_text(("", {}, None), **parent("m"))
    body = slide_text(
        ("say \u201chi\u201d", {}, {"glyph": "●"}),
        ("deep", {}, second),
        ("one", {"foregroundColor": theme}, {"glyph": "1."}),
        ("go", {"link": {"url": "u"}, "foregroundColor": theme}, None),
        **parent("l"),
    )
    loose = slide_text(('a "b"', {"backgroundColor": pink}, None))
    table = {
        "table": {"tableRows": [{"tableCells": [slide_text(("x\u2014y", {}, None))["shape"]]}]}
    }
    notes = {
        "notesProperties": {"speakerNotesObjectId": "n"},
        "pageElements": [{"objectId": "n", **slide_text(("it's", {"fontFamily": "Z"}, None))}],
    }
    deck = {
        "masters": [{"pageElements": [{"objectId": "m", **master}]}],
        "layouts": [{"pageElements": [{"objectId": "l", **layout}]}],
        "slides": [
            {"pageElements": [body, {"elementGroup": {"children": [loose, table]}}],
             "slideProperties": {"notesPage": notes}},
        ],
    }  # fmt: skip
    facts = gslides.read(deck, FileFacts("x", "x", "slide", "Google Slides"))
    assert dict(facts.counts["font"]) == {"Lora": 8 + 3 + 2, "Oswald": 4, "Arial": 5 + 3}
    assert dict(facts.counts["quotes"]) == {"curly": 2, "straight": 2 + 1}
    assert dict(facts.counts["bullet"]) == {"level 1: ●": 1, "level 2: ○": 1}
    assert dict(facts.counts["text color"]) == {"#ff0000": 8}
    assert dict(facts.counts["link color"]) == {"no color set": 1}
    assert dict(facts.counts["highlight color"]) == {"#ff0000": 5}
    assert facts.examples["dash"]["em dash"][0] == "slide 1, table"
    assert "body text size" not in facts.counts


def test_powerpoint_file(tmp_path):
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "The \u201cplan\u201d"
    body = slide.placeholders[1].text_frame
    body.text = "First"
    run = body.paragraphs[0].runs[0]
    run.font.name, run.font.color.rgb = "Verdana", RGBColor(0, 0xB0, 0x50)
    box = slide.shapes.add_group_shape().shapes.add_textbox(0, 0, 9, 9)
    box.text_frame.text = 'a "b"'
    table = slide.shapes.add_table(1, 1, 0, 0, 9, 9).table
    table.cell(0, 0).text = "x\u2014y"
    slide.notes_slide.notes_text_frame.text = "it's"
    path = tmp_path / "talk.pptx"
    deck.save(path)
    facts = read_path(path, 10)
    assert (facts.kind, facts.format) == ("slide", "PowerPoint")
    assert dict(facts.counts["font"]) == {"Calibri": 10 + 5 + 3, "Verdana": 5}
    assert dict(facts.counts["quotes"]) == {"curly": 2, "straight": 3}
    assert dict(facts.counts["bullet"]) == {"level 1: •": 1}
    assert dict(facts.counts["text color"]) == {"#00b050": 5}
    assert facts.counts["dash"]["em dash"] == 1


def test_a_powerpoint_file_is_compared_with_google_slides():
    decks = []
    for n in range(12):
        decks.append(FileFacts(f"d{n}", f"D{n}", "slide", "Google Slides", path=f"T/D{n}"))
        decks[-1].add("quotes", "curly", 3)
    new = FileFacts("p", "Talk.pptx", "slide", "PowerPoint", path="Talk.pptx", in_drive=False)
    new.add("quotes", "straight", 1)
    result = {f.feature: f for f in compare(new, Baseline(Rules(), decks))}
    assert result["file format"].advice == "Convert it to a Google Slides file"
    assert "12 Google Slides files mainly use curly" in result["quotes"].evidence


def test_a_switched_off_api_is_named_and_not_skipped():
    off = http_error(403, "Google Slides API has not been used in project 1 before")
    decks = SimpleNamespace(get=lambda **_: Request(off))
    api = drive.Drive(None, None, None, SimpleNamespace(presentations=lambda: decks))
    meta = {"id": "s", "name": "Talk", "path": "Talk"}
    meta["mimeType"] = "application/vnd.google-apps.presentation"
    with pytest.raises(drive.DriveError, match="Slides API"):
        api.read(meta)


def test_damaged_and_unknown_files_are_refused_plainly(tmp_path):
    with pytest.raises(Unreadable, match="could not be read"):
        read_office(b"not a zip", FileFacts("x", "a.docx", "doc", "Word"), 10)
    other = tmp_path / "a.pdf"
    other.write_bytes(b"")
    with pytest.raises(Unreadable, match="only"):
        read_path(other, 10)


# --- baseline ---------------------------------------------------------------


def test_nothing_is_reported_without_a_baseline_or_rules():
    levels = {f.level for f in compare(demo.friends_file(), Baseline(Rules()))}
    assert levels == {"info"}


def test_a_drive_with_other_habits_gets_the_opposite_answer():
    """The baseline is the person's own. Nobody's taste is built in."""
    drive_files = [
        demo.doc_facts(f"Memo {n}", "Memos", ["One\u2014two.", 'Say "hi".'], "Verdana")
        for n in range(1, 21)
    ]
    odd = demo.doc_facts("Memo 99", "Memos", ["One - two.", "Say “hi”."], "Georgia")
    result = found(odd, Baseline(Rules(), [*drive_files, odd]))
    assert result["dash"] == ["hyphen (once)"]
    assert result["quotes"] == ["curly (2 times)"]
    assert result["font"][0].startswith("Georgia")
    assert found(drive_files[0], Baseline(Rules(), [*drive_files, odd])) == {}


def test_a_file_is_never_its_own_evidence():
    files = demo.demo_drive()
    baseline = Baseline(Rules(), files)
    before = report.describe_baseline(baseline)
    evidence = next(f for f in compare(files[-3], baseline) if f.feature == "dash").evidence
    assert "other 39" in evidence and "0% use em dash" in evidence
    assert report.describe_baseline(baseline) == before


def test_common_problems_are_normal_and_rare_ones_are_reported():
    def sheet(n, errors):
        facts = FileFacts(f"s{n}", f"S{n}", "sheet", "Google Sheet", path=f"S/S{n}")
        if errors:
            facts.add("error cell", "#REF!")
        return facts

    rare = [sheet(n, n == 0) for n in range(20)]
    assert "error cell" in found(rare[0], Baseline(Rules(), rare))
    common = [sheet(n, n % 2 == 0) for n in range(20)]
    assert "error cell" not in found(common[0], Baseline(Rules(), common))


def test_custom_colors_are_judged_together():
    def doc(n, color):
        facts = FileFacts(f"c{n}", f"C{n}", "doc", "Google Doc", path=f"C/C{n}")
        facts.add("text color", color)
        return facts

    picker = [doc(n, "#000000") for n in range(20)]
    assert "text color" in found(doc(99, "#00b050"), Baseline(Rules(), picker))
    assert "text color" not in found(doc(99, "#1155cc"), Baseline(Rules(), picker))


def test_structure_is_learned():
    files = demo.demo_drive()
    baseline = Baseline(Rules(), files)
    result = {f.name: found(f, baseline) for f in files}
    assert result["Packing List: Trip Weald"]["location"] == ["Notes"]
    assert result["Field Notes (31)"]["name style"] == ["Title (1)"]
    loose = demo.doc_facts("Thoughts", "", ["Hello."])
    assert found(loose, baseline)["location"] == ["the top of the Drive"]


def test_office_files_do_not_set_the_norm():
    words = []
    for n in range(50):
        facts = demo.friends_file()
        facts.file_id = f"w{n}"
        words.append(facts)
    baseline = Baseline(Rules(), [*demo.demo_drive(), *words])
    assert baseline.norm("doc", "font")[0] == "Georgia"


def test_percent_never_claims_all_or_none():
    assert percent(0.999) == "over 99%"
    assert percent(0.001) == "under 1%"
    assert (percent(1), percent(0), percent(0.5)) == ("100%", "0%", "50%")


def test_duplicate_names_need_the_same_folder():
    a, b, c = (demo.doc_facts("Plan", folder, ["x"]) for folder in ("A", "A", "B"))
    assert len(duplicate_names([a, b, c])) == 2


# --- rules ------------------------------------------------------------------


def test_a_rule_outranks_the_majority():
    rules = Rules([Rule("font", ("doc",), allowed=("Lato",))])
    files = demo.demo_drive()
    result = compare(files[0], Baseline(rules, files))
    assert [(f.feature, f.basis) for f in result] == [("font", "your rule")]


def test_a_never_rule_leaves_other_values_to_the_baseline():
    rules = Rules([Rule("dash", forbidden=("en dash",))])
    result = {
        f.found: f.basis for f in compare(demo.friends_file(), Baseline(rules, demo.demo_drive()))
    }
    assert result["em dash (once)"] == "baseline"


def test_a_forbidden_habit_is_no_measure_for_other_files():
    rules = Rules([Rule("dash", forbidden=("hyphen",))])
    result = found(demo.friends_file(), Baseline(rules, demo.demo_drive()))
    assert "dash" not in result  # its em dash is fine, although every other file uses hyphens


def test_exempt_folder_and_rule_path():
    rules = parse_rules("""
        [[rule]]
        feature = "font"
        allowed = ["Lato"]
        path = "Notes/*"
        [[exempt]]
        path = "Handouts/*"
        features = ["font"]
    """)
    baseline = Baseline(rules, demo.demo_drive())
    handout = demo.doc_facts("Sheet", "Handouts", ["One\u2014two"], "Impact")
    assert set(found(handout, baseline)) == {"dash"}
    assert "font" in found(demo.demo_drive()[0], baseline)


@pytest.mark.parametrize(
    "text",
    [
        "not toml =",
        '[[rule]]\nfeature = "fnot"\nallowed = []',
        '[[rule]]\nfeature = "font"',
        '[[rule]]\nfeature = "font"\nallowed = ["A"]\nforbidden = ["B"]',
        '[[rule]]\nfeature = "font"\nallowed = "A"',
        '[[rule]]\nfeature = "font"\nallowed = ["A"]\nkinds = ["slides"]',
        '[[rule]]\nfeature = "font"\nallowed = ["A"]\nlevle = "fix"',
        "[settings]\nmin_fles = 3",
        '[[place]]\nname = "A*"',
        "[[exempt]]\nfeatures = []",
    ],
)
def test_mistakes_in_a_rules_file_are_refused(text):
    with pytest.raises(RulesError):
        parse_rules(text)


# --- a list in plain words --------------------------------------------------

WISHES = [
    ("1. Remove smart quotes from GSheets", "quotes in Sheets: never curly"),
    ("- Remove regular quotes from GDocs", "quotes in Docs: never straight"),
    ("Remove regular quotes from GSlides", "quotes in Slides: never straight"),
    ("Replace != TNR in GDoc/GSlides w/ TNR", "font in Docs and Slides: only Times New Roman"),
    ("Clear square bullets", "bullet in Docs and Slides: only the normal ● ○ ■"),
    ("Use curly quotes in Docs", "quotes in Docs: never straight"),
    ("Replace em dash (\"—\") w/ \"-\"", "dash: never em dash"),
    ("Replace minus sign (\"−\") w/ \"-\"", "dash: never minus sign"),
    ("Remove != \"-\" in document titles", "dash in name: only hyphen"),
    ("Replace != TNR in GDocs w/ TNR", "font in Docs: only Times New Roman"),
    ("Replace \"->\" & \"=>\" w/ arrows", "arrow: never typed -> or typed =>"),
    ("Remove [TBD] [TBI]", "placeholder: never [TBD] or [TBI]"),
    ("Replace \"(#)\" titles w/ \" - #\"", "name numbering: never (1)"),
    ("Replace \" - #\" titles w/ \" #\"", "name numbering: never - 1"),
    ("Change Arimo font", "font: never Arimo"),
    ("Remove file extensions", "name extension: none"),
    ("Remove hidden characters from GDocs", "hidden character in Docs: none"),
    ("Ensure no \"ERROR\" in GSheets", "error cell in Sheets: none"),
    ("Demote GDoc headings that are too long", "long heading in Docs: none"),
    ("Clear square bullets in Docs", "bullet in Docs: only the normal ● ○ ■"),
    ("Rename GDoc tabs to \"Tab 1\"", "tab name in Docs: only Tab 1 or one of several"),
    ("Make all links #1155cc", "link color: only #1155cc"),
    ("Remove GSheets rows/columns", "unused grid in Sheets: none"),
    ("Replace TRUE/FALSE in Sheets w/ checkbox", "yes/no text in Sheets: none"),
]  # fmt: skip


@pytest.mark.parametrize(("line", "meaning"), WISHES)
def test_plain_words_become_rules(line, meaning):
    result = understand(line)
    assert not result.unknown
    assert result.lines[0][1] == meaning
    assert parse_rules(to_toml(result.rules)) == result.rules


def test_color_swap_covers_each_place_a_color_can_be():
    rules = understand("Replace #00b050 green w/ #34a853").rules.rules
    assert {r.feature for r in rules} == {"text color", "highlight color", "cell color"}


def test_unknown_and_vague_lines_are_not_guessed():
    result = understand(
        "Organize my photos\nStandardize text size\nStandardize text size in Slides\n"
        "Address files with duplicate names\n"
    )
    assert result.unknown == [
        "Organize my photos",
        "Standardize text size in Slides",
    ]
    assert [line for line, _ in result.covered] == [
        "Standardize text size",
        "Address files with duplicate names",
    ]
    assert not result.rules.rules


def test_place_in_plain_words_keeps_capitals():
    result = understand('Files named "Invoice: *" belong in "Records/Invoices"')
    place = result.rules.places[0]
    assert (place.name, place.folder) == ("Invoice: *", "Records/Invoices")


# --- Drive access: an in-memory stand-in ------------------------------------


class Request:
    def __init__(self, answer):
        self.answer = answer

    def execute(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def http_error(status: int, reason: str = "") -> HttpError:
    return HttpError(SimpleNamespace(status=status, reason=reason), reason.encode())


DOC = "application/vnd.google-apps.document"
METAS = [
    {"id": "root", "name": "Top", "mimeType": drive.FOLDER},
    {"id": "f1", "name": "Notes", "mimeType": drive.FOLDER, "parents": ["root"]},
    *(
        {"id": f"doc{n}", "name": f"Day #{n}", "mimeType": DOC, "parents": ["f1"],
         "modifiedTime": "t1", "webViewLink": f"https://example.test/{n}"}
        for n in range(12)
    ),
    {"id": "pic", "name": "Photo", "mimeType": "image/png", "parents": ["f1"]},
]  # fmt: skip


class FakeGoogle:
    """Answers reads. It has no other method, so any other call fails the test."""

    def __init__(self):
        self.reads = []

    def files(self):
        return SimpleNamespace(list=self._list, get=self._get)

    def _list(self, q, fields, pageSize, pageToken):
        page = int(pageToken or 0)
        answer = {"files": [dict(m) for m in METAS[page * 8 : page * 8 + 8]]}
        if (page + 1) * 8 < len(METAS):
            answer["nextPageToken"] = str(page + 1)
        return Request(answer)

    def _get(self, fileId, fields):
        found = next((dict(m) for m in METAS if m["id"] == fileId), None)
        return Request(found or http_error(404))

    def documents(self):
        return SimpleNamespace(get=self._doc)

    def _doc(self, documentId, includeTabsContent):
        self.reads.append(documentId)
        text = "One\u2014two" if documentId == "doc3" else "One - two"
        return Request(demo.google_doc([text]))


@pytest.fixture
def google(monkeypatch, tmp_path):
    fake = FakeGoogle()
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        cli.Drive, "connect", lambda token, rows: drive.Drive(fake, fake, fake, fake, max_rows=rows)
    )
    return fake


def test_first_check_records_the_baseline_and_later_ones_keep_it(google, capsys):
    assert cli.main(["check", "--all"]) == 0
    out = capsys.readouterr().out
    assert "First run: recording" in out
    assert "12 files checked, 1 with differences" in out
    assert "Notes/Day #3" in out
    assert len(google.reads) == 12

    assert cli.main(["check", "--all"]) == 0
    out = capsys.readouterr().out
    assert "First run" not in out and "0 new or changed" in out
    assert len(google.reads) == 12

    assert cli.main(["learn"]) == 0
    assert "--refresh" in capsys.readouterr().out
    assert cli.main(["baseline"]) == 0
    assert "12 of 12 files named 'Title #1'" in capsys.readouterr().out


def test_check_one_folder_and_an_unknown_one(google, capsys):
    assert cli.main(["check", "--folder", "Notes"]) == 0
    assert cli.main(["check", "--folder", "Nowhere"]) == 2
    assert "No files" in capsys.readouterr().err


def test_check_a_local_file_without_an_account(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path / "home"))
    path = tmp_path / "Trip.docx"
    path.write_bytes(demo.word_file())
    assert cli.main(["check", str(path)]) == 0
    assert "No baseline yet" in capsys.readouterr().out
    wishes = tmp_path / "mine.txt"
    wishes.write_text("Replace em dash with -\n", "utf-8")
    assert cli.main(["rules", str(wishes)]) == 0
    assert "Nothing saved yet" in capsys.readouterr().out
    assert cli.main(["rules", str(wishes), "--save"]) == 0
    assert cli.main(["rules", str(wishes), "--save"]) == 0
    assert "earlier rules are kept" in capsys.readouterr().out
    assert cli.main(["check", str(path), "--csv", str(tmp_path / "r.csv")]) == 0
    rows = list(csv.reader((tmp_path / "r.csv").open(encoding="utf-8-sig")))
    assert any(r[4] == "em dash (once)" and r[7] == "your rule" for r in rows)


def test_plain_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path))
    assert cli.main(["check"]) == 2
    assert cli.main(["check", "nope.docx"]) == 2
    assert cli.main(["check", "https://docs.google.com/document/d/abcdefghijklmnopqrst/edit"]) == 2
    assert cli.main(["login", "missing.json"]) == 2
    err = capsys.readouterr().err
    assert "Say what to check" in err and "Not a Drive link" in err and "Not signed in" in err


def test_busy_answers_are_tried_again_and_others_are_not():
    waits: list[float] = []
    answers = [http_error(429), http_error(503), http_error(403, "rateLimitExceeded"), "ok"]
    request = SimpleNamespace(execute=lambda: Request(answers.pop(0)).execute())
    assert drive.execute(request, waits.append) == "ok"
    assert len(waits) == 3 and waits[0] < waits[2]
    with pytest.raises(HttpError):
        drive.execute(Request(http_error(404)), waits.append)
    assert len(waits) == 3


def test_link_forms():
    fid = "1AbCdEfGhIjKlMnOpQ_-x"
    for link in (
        fid,
        f"https://docs.google.com/document/d/{fid}/edit?tab=t.0",
        f"https://drive.google.com/open?id={fid}",
    ):
        assert drive.file_id(link) == fid


# --- safety -----------------------------------------------------------------


def test_only_read_access_to_existing_files_is_asked_for():
    assert [s.rsplit("/", 1)[1] for s in drive.SCOPES] == ["drive.readonly", "drive.file"]


def test_only_the_report_writes_to_google():
    api = r"(api|files\(\)|values\(\)|documents\(\)|spreadsheets\(\))"
    writes = re.compile(rf"batchUpdate\(|{api}\s*\.(create|update|append|delete|copy)\(")
    package = Path(inspect.getfile(drivenorm)).parent
    users = {p.name for p in package.rglob("*.py") if writes.search(p.read_text("utf-8"))}
    assert users == {"report.py"}


def test_private_files_are_private(tmp_path):
    Store(tmp_path / "drive.sqlite").close()
    drive.save_token(SimpleNamespace(to_json=lambda: "{}"), tmp_path / "token.json")
    for name in ("drive.sqlite", "token.json"):
        mode = stat.S_IMODE((tmp_path / name).stat().st_mode)
        assert mode == 0o600 or not hasattr(stat, "UF_HIDDEN") or mode & 0o077 == 0


def test_text_from_a_file_cannot_become_a_formula(tmp_path):
    facts = FileFacts("x", "=HYPERLINK(1)", "doc", "Google Doc", path="=HYPERLINK(1)")
    facts.add("placeholder", "[TBD]", snippet="=1+1 [TBD]")
    rules = Rules([Rule("placeholder", allowed=())])
    findings = compare(facts, Baseline(rules))
    report.to_csv(findings, tmp_path / "r.csv")
    assert ",=" not in (tmp_path / "r.csv").read_text("utf-8-sig")

    calls = []

    class Sheets:
        def spreadsheets(self):
            return self

        def values(self):
            return SimpleNamespace(update=lambda **k: calls.append(k) or Request({}))

        def create(self, **k):
            sheet = {"properties": {"sheetId": 1}}
            return Request({"spreadsheetId": "s", "spreadsheetUrl": "url", "sheets": [sheet]})

        def batchUpdate(self, **k):
            return Request({})

    assert report.to_google_sheet(Sheets(), findings, "t", "Arial") == "url"
    assert calls[0]["valueInputOption"] == "RAW"


def test_facts_survive_storage(tmp_path):
    store = Store(tmp_path / "d.sqlite")
    facts = demo.friends_file()
    store.save(facts)
    assert store.files() == [facts]
    assert store.recorded() is None
    store.record_baseline()
    store.keep_only([])
    assert store.files() == [] and store.baseline() == [facts]
    store.close()


def test_demo_and_feature_list(capsys):
    assert cli.main(["demo"]) == 0
    assert "not understood" in capsys.readouterr().out
    assert cli.main(["features"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == len(FEATURES)


def test_empty_book_is_fine():
    book = openpyxl.Workbook()
    out = BytesIO()
    book.save(out)
    read_office(out.getvalue(), FileFacts("x", "a.xlsx", "sheet", "Excel"), 10)


def test_a_lost_connection_is_tried_again_and_then_said_plainly():
    answers = [TimeoutError(), ConnectionResetError(), {"ok": 1}]
    request = SimpleNamespace(execute=lambda: Request(answers.pop(0)).execute())
    assert drive.execute(request, sleep=lambda _: None) == {"ok": 1}
    with pytest.raises(drive.DriveError, match="connection"):
        drive.execute(Request(TimeoutError()), sleep=lambda _: None)


def test_a_very_repetitive_answer_is_not_taken_for_an_attack():
    import gzip

    from httplib2 import _decompressContent

    body = b"0" * 20_000_000
    answer = {"content-encoding": "gzip"}
    limits = drive.new_http().limit_kwargs
    assert len(_decompressContent(answer, gzip.compress(body), limits)) == len(body)


def test_small_tabs_share_a_request_and_big_ones_do_not():
    asked = []
    sizes = {"A": 100, "B's": 100, "Big": 5000}
    tabs = [
        {"properties": {"title": t, "gridProperties": {"rowCount": n, "columnCount": 26}}}
        for t, n in sizes.items()
    ]

    def get(spreadsheetId, fields, ranges=None):
        if ranges is None:
            return Request({"sheets": tabs})
        asked.append(ranges)
        names = [r.rsplit("!", 1)[0].strip("'").replace("''", "'") for r in ranges]
        data = [{"rowData": [{"values": [cell(n)]}]} for n in names]
        pairs = zip(names, data, strict=True)
        return Request({"sheets": [{"properties": {"title": n}, "data": [d]} for n, d in pairs]})

    sheets = SimpleNamespace(spreadsheets=lambda: SimpleNamespace(get=get))
    api = drive.Drive(None, None, sheets, None)
    mime = "application/vnd.google-apps.spreadsheet"
    facts = api.read({"id": "s", "name": "S", "path": "S", "mimeType": mime})
    assert asked == [["'A'!1:100", "'B''s'!1:100"], ["'Big'!1:5000"]]
    assert facts.counts["font"].total() == 3


def test_sheets_reads_are_spread_out(monkeypatch):
    waits = []
    monkeypatch.setattr(drive.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(drive.time, "sleep", waits.append)
    pace = drive.Pace(2)
    for _ in range(3):
        pace.wait()
    assert waits == [0, 2, 4]
