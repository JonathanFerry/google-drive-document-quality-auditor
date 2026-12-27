"""The defects that a second reviewer found in the repairs of the first review."""

from __future__ import annotations

import csv
import io
import itertools
import random

import docx
import openpyxl
import pytest
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt
from openpyxl.chart import BarChart, Reference

from drivenorm import drive, wishes
from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.compare import duplicate_names, judge
from drivenorm.facts import OUTSIDE
from drivenorm.rules import Place, Rules, RulesError, parse_rules
from drivenorm.store import status_of
from drivenorm.text import scan_text
from drivenorm.wishes import understand
from tests.support import FakeGoogle, doc_json, run, sign_in, tidy_drive
from tests.test_review import RULE, office
from tests.test_statistics import flagged, make

# --- plain words ---


@pytest.mark.parametrize(
    "line",
    [
        'Files named "Invoice: *" do not belong in "Archive"',
        'Files named "Invoice: *" never belong in "Archive"',
        'Don\'t put files named "Invoice: *" in "Archive"',
        'Files named "Invoice: *" belong in "Records", except in "2025"',
        'Files named "Invoice: *" belong in "Records" or in "Archive"',
        "Prefer Georgia to Arial",
        "Ensure em dashes are used",
        "Standardize on em dashes",
        "Make dashes em dashes",
        "Make all quotes curly",
        "Turn on smart quotes",
        "Standardize on curly quotes",
        "Use Georgia everywhere, Sheets excluded",
        "Use Georgia excluding Sheets",
        "Use Georgia minus Sheets",
        "Remove em dashes from everything save Sheets",
        "Remove em dashes, leaving Sheets alone",
        "Remove em dashes and keep en dashes",
        "Remove Arial and keep Georgia",
        "Ensure non-breaking spaces before units",
        "Ensure every name has an extension",
        "Remove checkboxes",
        "Set links in Docs to #1155cc and in Slides to #0000ff",
        "Use Georgia in the Reports folder",
        'Use Georgia in "Reports"',
        "Use Georgia for headings",
        "Use Georgia in headings",
        "Use Georgia in titles",
        "Remove curly quotes in titles",
        "Remove em dashes in Docs and en dashes in Slides",
        "Use ❖ bullets",
        "Use square bullets",
        "Remove ● bullets",
        "Remove highlights",
        "Remove conditional formatting",
        "Remove quotes",
        "Replace spaces with non-breaking spaces",
        "Fix links",
        "Remove em dashes in bullets",
        "Remove curly quotes in comments",
        "Use Georgia bullets",
        "Use Georgia in empty rows",
        "Use Georgia for numbers",
        "Remove em dashes and smart quotes",
        "Replace em dashes and curly quotes with -",
    ],
)
def test_what_is_not_fully_understood_is_not_used(line):
    result = understand(line)
    assert (result.rules.rules, result.rules.places, result.covered) == ([], [], [])
    assert result.unknown == [line]


@pytest.mark.parametrize(
    ("line", "meaning"),
    [
        ("Set quotes to curly", "quotes: never straight"),
        ("Convert quotes to straight", "quotes: never curly"),
        ("Only use Georgia", "font: only Georgia"),
        ("Docs should use Georgia", "font in Docs: only Georgia"),
        ("Please replace em dash with -", "dash: never em dash"),
        ("Replace em and en dashes with -", "dash: never em dash or en dash"),
        ("Replace Arial with Georgia in Docs", "font in Docs: never Arial"),
        ("Replace all fonts with Georgia in Docs", "font in Docs: only Georgia"),
        ("Change #ff0000 links to #1155cc", "link color: never #ff0000"),
        ("Replace #ff0000 and #ee0000 with #1155cc", "text color: never #ff0000 or #ee0000"),
        ("Use Arial instead of Georgia", "font: only Arial"),
        ("Remove #ff0000 links", "link color: never #ff0000"),
        ("Change links to #1155cc", "link color: only #1155cc"),
        ("Replace [TBD] with [TBI]", "placeholder: never [TBD]"),
        ("Ensure no errors in Sheets", "error cell in Sheets: none"),
        ('Files named "A: *" should go into "B/C"', "location: A: * in B/C"),
    ],
)
def test_ordinary_lines_are_understood(line, meaning):
    ((_, said),) = understand(line).lines
    assert said.split("; ")[0] == meaning


def test_one_unknown_word_is_enough_to_refuse_a_line():
    """However a limit is phrased, its words are not in the list of known ones."""
    known = ["Replace em dash with -", "Use Georgia in Docs", "Remove smart quotes from Sheets"]
    rng = random.Random(3)
    odd = ["barring", "lest", "save", "sans", "mostly", "rarely", "sometimes", "until"]
    odd += ["Tuesday", "mine", "theirs", "hardly"]
    for line, word in itertools.product(known, odd):
        words = line.split()
        words.insert(rng.randrange(1, len(words) + 1), word)
        assert understand(" ".join(words)).unknown, words
    assert not wishes.KNOWN & {w.lower() for w in odd}


# --- what was not judged ---


@pytest.fixture
def google(monkeypatch, tmp_path):
    return sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))


def test_a_check_of_many_files_says_what_was_not_judged(google, capsys, tmp_path):
    decks = google.folder("Decks")
    for n in range(2):
        odd = doc_json("One - two.", bullets=[(0, "❖", "x")])
        google.add(f"document-odd-{n:03}", f"Odd #{n}", odd, decks)
    said = run(capsys, "check", "--all")[1]
    assert "Not judged (too few files, or no clear habit):" in said
    assert "  Google Docs: bullet, level 1, name style" in said
    out = tmp_path / "a.csv"
    run(capsys, "check", "--all", "--csv", out)
    rows = list(csv.DictReader(io.StringIO(out.read_text("utf-8-sig"))))
    (row,) = [r for r in rows if r["What"] == "Not judged in Google Docs"]
    assert row["File"] == "(all files)" and row["Found"] == "bullet, level 1, name style"


def test_names_that_could_not_be_compared_leave_a_gap():
    files = [make(n, name=f"Day #{n}", **{"name style": "Title #1"}) for n in range(10)]
    odd = make(99, name="Invoice - weird", **{"name style": "Category - Title"})
    rules = Rules([], [Place("Invoice*", "Bills")])
    verdict = judge(odd, Baseline(rules, files))
    assert [f.feature for f in verdict.findings] == ["location"]
    assert [str(g) for g in verdict.gaps] == ["name style: the file belongs in another folder"]


# --- other people's folders ---


def test_folders_outside_the_drive_are_not_taken_for_one_folder():
    bills = [make(n, folder=OUTSIDE, name=f"Invoice: {n}", **{"name style": "Category: Title"})
             for n in range(12)]  # fmt: skip
    away = make(50, folder="Notes", name="Invoice: 50", **{"name style": "Category: Title"})
    odd = make(51, folder=OUTSIDE, name="Other", **{"name style": "Title"})
    files = [*bills, away, odd]
    assert flagged(away, files) == flagged(odd, files) == {}
    assert [str(g) for g in judge(odd, Baseline(Rules(), files)).gaps] == [
        "location: its folder is not in your Drive",
        "name style: its folder is not in your Drive",
    ]
    same = [make(n, folder=OUTSIDE, name="Same") for n in (1, 2)]
    assert duplicate_names(same, Rules()) == []


# --- rules for overlapping parts ---


def test_only_the_closest_larger_part_can_contradict():
    text = (
        RULE.format("font", 'allowed = ["Georgia"]')
        + RULE.format("font", 'allowed = ["Arial"]\npath = "R/*"')
        + RULE.format("font", 'forbidden = ["Georgia"]\npath = "R/26/*"')
    )
    rules = parse_rules(text).find("doc", "R/26/A", "font")
    assert not any(r.breaks("Arial") for r in rules)


def test_the_case_of_a_font_is_no_contradiction():
    parse_rules(RULE.format("font", 'allowed = ["Georgia"]') * 2)
    parse_rules(
        RULE.format("font", 'allowed = ["Georgia"]') + RULE.format("font", 'allowed = ["georgia"]')
    )


@pytest.mark.parametrize(("one", "two"), [("A/*", "*/B"), ("R", "R*"), ("*", "**")])
def test_of_two_equal_parts_the_last_rule_counts(one, two):
    rules = parse_rules(
        RULE.format("font", f'allowed = ["Georgia"]\npath = "{one}"')
        + RULE.format("font", f'allowed = ["Arial"]\npath = "{two}"')
    )
    found = rules.find("doc", "A/B" if one == "A/*" else "R/x", "font")
    assert [r.allowed for r in found] == [("Arial",)]


def test_two_ways_to_write_one_folder_are_the_same_folder():
    text = RULE.format("font", 'allowed = ["Georgia"]\npath = "Reports"')
    text += RULE.format("font", 'allowed = ["Arial"]\npath = "Reports/*"')
    with pytest.raises(RulesError, match="contradict"):
        parse_rules(text)


def test_the_palette_cannot_be_forbidden():
    with pytest.raises(RulesError, match="only be allowed"):
        parse_rules(RULE.format("text color", 'forbidden = ["google palette"]'))


# --- content that is not read ---


def test_word_charts_and_equations_are_noted():
    document = docx.Document()
    math = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
    document.element.body.insert(
        0, parse_xml(f"<w:p {nsdecls('w')} {math}><m:oMath><m:r><m:t>a</m:t></m:r></m:oMath></w:p>")
    )
    assert office(document.save, "a.docx").notes == ["The text of equations was not read"]


def test_exact_line_spacing_is_a_value_of_its_own():
    document = docx.Document()
    document.add_paragraph("Tight").paragraph_format.line_spacing = Pt(40)
    assert office(document.save, "a.docx").counts["line spacing"] == {"exactly 40 pt": 1}
    parse_rules(RULE.format("line spacing", 'forbidden = ["exactly 40 pt"]'))


@pytest.mark.parametrize("sheet", [True, False])
def test_excel_charts_are_noted_wherever_they_are(sheet):
    book = openpyxl.Workbook()
    book.active["A1"] = 1
    chart = BarChart()
    chart.add_data(Reference(book.active, min_col=1, min_row=1))
    (book.create_chartsheet() if sheet else book.active).add_chart(chart)
    assert office(book.save, "a.xlsx").notes == ["The text of charts was not read"]


# --- files on the computer ---


def test_no_existing_file_is_replaced_not_even_a_report(tmp_path, monkeypatch, capsys):
    """Someone may have added notes to it."""
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path / "home"))
    path, out = tmp_path / "a.docx", tmp_path / "out.csv"
    docx.Document().save(path)
    assert run(capsys, "check", path, "--csv", out)[0] == 0
    before = out.read_bytes()
    code, said = run(capsys, "check", path, "--csv", out)
    assert code == 2 and "already exists" in said and out.read_bytes() == before


def test_names_that_differ_only_in_case_are_one_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path / "home"))
    path = tmp_path / "a.docx"
    docx.Document().save(path)
    out = ("--csv", tmp_path / "r.txt", "--json", tmp_path / "R.txt")
    code, said = run(capsys, "check", path, *out)
    assert code == 2 and "two different files" in said


def test_much_xml_is_refused_with_the_real_reason(monkeypatch):
    monkeypatch.setattr("drivenorm.readers.local.MAX_XML", 1000)
    with pytest.raises(ValueError, match="MB of XML"):
        office(openpyxl.Workbook().save, "a.xlsx")


# --- smaller ones ---


@pytest.mark.parametrize("tab", ["FILES", "Files details", "About"])
def test_a_change_in_any_tab_makes_a_new_report(google, capsys, tab):
    run(capsys, "check", "--all", "--sheet")
    (first,) = google.made
    del google.grids[first["id"]][tab][2:]
    assert "already" not in run(capsys, "check", "--all", "--sheet")[1]
    assert len(google.made) == 2


def test_the_way_to_accept_gaps_is_named(google, capsys):
    google.fail["doc", "document-number-003"] = RuntimeError
    google.fail["doc", "document-number-003"] = _forbidden()
    assert "drivenorm learn --allow-incomplete" in run(capsys, "check", "--all")[1]


def _forbidden():
    from tests.support import http_error

    return http_error(404)


@pytest.mark.parametrize(
    ("text", "hyphen"),
    [
        ("1.2-1.8", True), ("9.30-9.45", True), ("1,500-2,000", True), ("500-1000", True),
        ("1990-95", True), ("2010-12", False), ("555-1234", False), ("1.8-1.2", False),
        ("1.2.3-1.2.4", False),
    ],
)  # fmt: skip
def test_ranges_of_other_numbers(text, hyphen):
    facts = make(1)
    scan_text(facts, f"From {text} here", "")
    assert ("dash" in facts.counts) == hyphen


def test_a_single_file_and_many_say_the_same_about_gaps():
    files = [make(n, dash="hyphen") for n in range(3)]
    many = run_audit("x", [status_of(f) for f in files], Baseline(Rules(), files), None, max_rows=5)
    one = run_audit("x", [status_of(files[0])], Baseline(Rules(), files), None, max_rows=5)
    assert many.unjudged == one.unjudged == {"doc": ["dash"]}


# --- found by the first scan of a real Drive with this version ---


def test_no_pair_of_numbers_stops_the_reading():
    """ "8-8:30" and "12.5-14" did."""
    rng = random.Random(5)
    numbers = ["8", "8:30", "12.5", "14", "1,500", "1.2.3", "007", "1990", "95", "555", "٣"]
    numbers += ["".join(rng.choices("0123456789.,:", k=rng.randint(1, 6))) for _ in range(300)]
    for first, last in itertools.product(numbers, repeat=2):
        scan_text(make(1), f"From {first}-{last} here", "")


@pytest.mark.parametrize("text", ["8-8:30", "9:30-5", "12.5-14"])
def test_ranges_with_hours_and_fractions_count(text):
    facts = make(1)
    scan_text(facts, f"From {text} here", "")
    assert facts.counts["dash"] == {"hyphen": 1}


def test_a_file_the_program_fails_on_does_not_stop_the_others(google, capsys, monkeypatch):
    read = drive.gdoc.read

    def failing(document, facts):
        if facts.file_id == "document-number-003":
            raise KeyError("a shape nobody thought of")
        return read(document, facts)

    monkeypatch.setattr(drive.gdoc, "read", failing)
    code, said = run(capsys, "check", "--all")
    assert code == 1
    assert "Day #3: the program failed on this file (KeyError)" in said
    assert "drivenorm learn --allow-incomplete" in said
