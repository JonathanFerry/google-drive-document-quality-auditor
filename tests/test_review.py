"""One test or more for every defect that an independent reviewer found in version 0.2
before it was released. Each failed on the code the reviewer saw."""

from __future__ import annotations

import io
import json
import zipfile

import docx
import openpyxl
import pptx
import pytest
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from drivenorm import scan as scanning
from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.compare import compare, duplicate_names
from drivenorm.facts import FileFacts
from drivenorm.readers import local
from drivenorm.report import printable
from drivenorm.rules import Exemption, Place, Rule, Rules, RulesError, matches, parse_rules
from drivenorm.store import StoreError, status_of
from drivenorm.text import scan_name, scan_text
from drivenorm.wishes import understand
from tests.support import FakeGoogle, committed, doc_json, http_error, run, sign_in, tidy_drive
from tests.test_statistics import flagged, make


@pytest.fixture
def google(monkeypatch, tmp_path):
    return sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))


# --- rules in plain words that came out reversed ---


@pytest.mark.parametrize(
    "line",
    [
        "Ignore em dashes in Slides",
        "Em dashes are fine in Docs",
        "Use Georgia except in Sheets",
        "Use straight quotes except in Docs",
        "Keep curly quotes out of Sheets",
        "Remove em dashes everywhere but Slides",
        "Replace em dash with - outside Docs",
        "Use Georgia, other than in Sheets",
        "Em dashes: allowed",
        "Always use em dashes",
        "Prefer em dashes",
        "Skip em dashes in Sheets",
        "I like em dashes",
        "Remove em dashes if they are typed twice",
        "Replace curly quotes, apart from those in Docs",
    ],
)
def test_a_line_that_is_not_plainly_understood_is_said_to_be(line):
    result = understand(line)
    assert result.rules.rules == [] and result.unknown == [line]


@pytest.mark.parametrize(
    ("line", "rules"),
    [
        ("Always use curly quotes", [("quotes", None, ("straight",))]),
        ("Change en dash to em dash", [("dash", None, ("en dash",))]),
        ("Convert em dashes into -", [("dash", None, ("em dash",))]),
        ("Use Georgia or Arial in Docs", [("font", ("Georgia", "Arial"), ())]),
        ("Never use em dashes", [("dash", None, ("em dash",))]),
        ("Always replace em dash with -", [("dash", None, ("em dash",))]),
    ],
)
def test_a_line_keeps_its_direction(line, rules):
    found = [(r.feature, r.allowed, r.forbidden) for r in understand(line).rules.rules]
    assert found == rules


def test_a_reversed_rule_is_not_saved(google, capsys, tmp_path):
    wishes = tmp_path / "list.txt"
    wishes.write_text("Always use em dashes\n", "utf-8")
    code, said = run(capsys, "rules", wishes, "--save")
    assert code == 1 and "Nothing saved" in said
    assert not (tmp_path / "home/rules.toml").exists()


# --- rules files that did nothing, or could not be met ---

RULE = '[[rule]]\nfeature = "{}"\n{}\n'


@pytest.mark.parametrize(
    ("feature", "rest"),
    [
        ("text size", 'allowed = ["11 pt"]\nkinds = ["doc"]'),
        ("error cell", 'allowed = []\nkinds = ["doc"]'),
        ("bullet", 'allowed = []\nkinds = ["sheet", "doc"]'),
    ],
)
def test_a_rule_for_a_kind_of_file_that_never_has_it_is_refused(feature, rest):
    with pytest.raises(RulesError, match=r"only .* have it"):
        parse_rules(RULE.format(feature, rest))


@pytest.mark.parametrize(
    ("feature", "typed", "real"),
    [
        ("line spacing", "1.0", "1"),
        ("body text size", "11.0 pt", "11 pt"),
        ("body text size", "11.50 pt", "11.5 pt"),
        ("font", "georgia", "Georgia"),
        ("link color", "#1155CC", "#1155cc"),
    ],
)
def test_a_value_may_be_typed_another_way(feature, typed, real):
    (allowed,) = parse_rules(RULE.format(feature, f'allowed = ["{typed}"]')).rules
    (forbidden,) = parse_rules(RULE.format(feature, f'forbidden = ["{typed}"]')).rules
    assert not allowed.breaks(real) and forbidden.breaks(real)


def test_the_rule_for_the_smaller_part_of_the_drive_wins():
    rules = parse_rules(
        RULE.format("font", 'allowed = ["Georgia"]')
        + RULE.format("font", 'allowed = ["Arial"]\npath = "Reports/*"')
        + RULE.format("font", 'forbidden = ["Lora"]\npath = "Reports/2026/*"')
    )

    def broken(path, font):
        return any(r.breaks(font) for r in rules.find("doc", path, "font"))

    assert not broken("Notes/A", "Georgia") and broken("Notes/A", "Arial")
    assert not broken("Reports/A", "Arial") and broken("Reports/A", "Georgia")
    assert broken("Reports/2026/A", "Lora") and not broken("Reports/2026/A", "Arial")


def test_a_smaller_part_cannot_forbid_all_that_is_allowed():
    text = RULE.format("font", 'allowed = ["Georgia"]')
    text += RULE.format("font", 'forbidden = ["georgia"]\npath = "Reports/*"')
    with pytest.raises(RulesError, match="contradict"):
        parse_rules(text)


@pytest.mark.parametrize("pattern", ["Handouts", "Handouts/", "/Handouts/*", "Handouts/*"])
def test_a_folder_can_be_written_in_any_usual_way(pattern):
    (exemption,) = parse_rules(f'[[exempt]]\npath = "{pattern}"').exemptions
    assert exemption.covers("Handouts/A", "") and exemption.covers("Handouts/B/C", "")
    assert not exemption.covers("Handouts 2/A", "") and not exemption.covers("My/Handouts/A", "")


def test_a_path_that_is_only_a_slash_is_refused():
    with pytest.raises(RulesError, match="path"):
        parse_rules('[[exempt]]\npath = "/"')


def test_only_a_star_is_a_wildcard():
    assert matches("[Draft] Plan", "[Draft] *") and not matches("D Plan", "[Draft] *")
    assert matches("What? A", "What? *") and not matches("Whats A", "What? *")
    rules = Rules([], [Place("Invoice: *", "Records/[2024]")])
    at_home = make(1, folder="Records/[2024]", name="Invoice: 1")
    assert flagged(at_home, [], rules) == {}


def test_a_pattern_that_fits_no_file_is_pointed_out(google, capsys, tmp_path):
    (tmp_path / "home/rules.toml").write_text(
        '[[exempt]]\npath = "Hand-outs/*"\n[[exempt]]\npath = "Notes"\nfeatures = ["font"]\n'
        '[[place]]\nname = "Bill: *"\nfolder = "Bills"\n'
        + RULE.format("font", 'allowed = ["Georgia"]\npath = "Rep/*"'),
        "utf-8",
    )
    said = run(capsys, "check", "--all")[1]
    assert "3 of your rules fit no file: Hand-outs/*, Rep/*, Bill: *" in said
    assert "fit no file" not in run(capsys, "check", "document-number-001")[1]


# --- baselines from half a scan ---


def test_a_second_scan_cannot_shrink_the_baseline(google, capsys, monkeypatch):
    """Another process lists the files anew just before the baseline would be recorded."""
    run(capsys, "learn")
    before = run(capsys, "baseline")[1]
    not_read = scanning.Store.not_read

    def meanwhile(self):
        with self.db:
            self.db.execute("UPDATE files SET facts = NULL, status = 'stale' WHERE id LIKE '%00%'")
        return not_read(self)

    monkeypatch.setattr(scanning.Store, "not_read", meanwhile)
    code, said = run(capsys, "learn", "--refresh")
    assert code == 1 and "kept" in said
    assert run(capsys, "baseline")[1] == before


def test_the_baseline_is_recorded_while_other_scans_are_locked_out(google, capsys, monkeypatch):
    record, locked = scanning.Store.record_baseline, []

    def recording(self, *args):
        try:
            with self.scanning():
                locked.append(False)
        except StoreError:
            locked.append(True)
        return record(self, *args)

    monkeypatch.setattr(scanning.Store, "record_baseline", recording)
    assert run(capsys, "learn")[0] == 0 and locked == [True]


@pytest.mark.parametrize("command", [("learn",), ("check", "--all")])
def test_a_first_run_that_mostly_failed_is_no_baseline(google, capsys, command):
    for n in range(12):
        google.fail["doc", f"document-number-{n:03}"] = http_error(500)
    code, said = run(capsys, *command)
    assert code == 1 and "12 files could not be read, so no baseline was recorded" in said
    google.fail.clear()
    google.change("document-number-003", doc_json("One\u2014two."))
    code, said = run(capsys, "check", "--all")
    assert code == 0 and "13 of 13 comparable" in said


def test_a_first_baseline_with_gaps_can_be_accepted(google, capsys):
    google.fail["doc", "document-number-003"] = http_error(404)
    assert run(capsys, "learn")[0] == 1
    code, said = run(capsys, "learn", "--allow-incomplete")
    assert code == 1 and "Baseline of 13 files" in said and "incomplete" in said


# --- reports that contradicted themselves ---


def audited(files, rules=None, **more):
    baseline = Baseline(rules or Rules(), files)
    return run_audit("x", [status_of(f) for f in files], baseline, None, max_rows=5, **more)


def test_what_is_reported_is_not_also_called_too_common():
    files = [make(n, font="Arial" if n < 2 else "Georgia") for n in range(19)]
    audit = audited(files)
    assert [f.feature for f in audit.findings] == ["font", "font"]
    assert audit.common == {} and audit.unjudged == {}


def test_a_habit_is_not_judged_only_for_the_files_it_was_not_judged_for():
    files = [make(n, font="Georgia" if n < 10 else f"Font {n}") for n in range(17)]
    audit = audited(files)
    judged = {f.file_id for f in audit.findings if f.feature == "font"}
    left = {i for i, gaps in audit.gaps.items() if any(g.track == "font" for g in gaps)}
    assert not judged & left
    assert judged | left | {"id0"} >= {f"id{n}" for n in range(10, 17)}


def test_each_file_says_what_was_not_judged_and_why():
    files = [make(n, dash="em dash" if n < 4 else "hyphen") for n in range(20)]
    files += [make(50 + n, **{"bullet": "level 3: x"}) for n in range(3)]
    data = json.loads(audited(files).to_json())
    assert data["not_judged"] == {"doc": ["bullet, level 3"]}  # one name, not two
    assert data["too_common_to_report"] == {"doc": ["dash: em dash (4 of 20 files)"]}
    by_id = {f["file_id"]: f["not_judged"] for f in data["files"]}
    assert by_id["id1"] == ["dash: em dash: too common to be unusual"]
    assert by_id["id10"] == []
    assert by_id["id51"] == ["bullet, level 3: too few comparable files"]


def test_places_and_names_that_were_not_judged_are_disclosed():
    files = [make(n, name=f"Invoice: {n}", folder="Bills" if n < 3 else "Else") for n in range(4)]
    files += [make(20 + n, folder="Few", **{"name style": "Title"}) for n in range(3)]
    assert audited(files).unjudged == {"doc": ["location", "name style"]}


def test_a_rule_against_the_usual_value_is_disclosed():
    files = [make(n, dash="em dash" if n else "minus sign") for n in range(20)]
    audit = audited(files, Rules([Rule("dash", forbidden=("em dash",))]))
    assert len(audit.findings) == 19 and audit.unjudged == {"doc": ["dash"]}
    (gap,) = audit.gaps["id0"]
    assert gap.why == "your rule forbids the usual value"


# --- files that were written over ---


@pytest.mark.parametrize("option", ["--csv", "--json"])
def test_a_report_never_replaces_another_file(tmp_path, monkeypatch, capsys, option):
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path / "home"))
    path = tmp_path / "contract.docx"
    docx.Document().save(path)
    before = path.read_bytes()
    code, said = run(capsys, "check", path, option, path)
    assert code == 2 and "is not a report" in said and path.read_bytes() == before
    out = tmp_path / "out.txt"
    assert run(capsys, "check", path, option, out)[0] == 0
    assert run(capsys, "check", path, option, out)[0] == 0  # an earlier report may be replaced


def test_two_reports_cannot_share_a_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path / "home"))
    path, out = tmp_path / "a.docx", tmp_path / "out"
    docx.Document().save(path)
    code, said = run(capsys, "check", path, "--csv", out, "--json", out)
    assert code == 2 and "two different files" in said and not out.exists()


# --- folders of other people ---


def test_a_file_in_someone_elses_folder_is_not_at_the_top(google, capsys):
    google.metas["theirs"] = {
        "id": "theirs", "name": "Team Records", "mimeType": "application/vnd.google-apps.folder",
        "ownedByMe": False,
    }  # fmt: skip
    google.add("document-in-theirs", "Plan", doc_json("One - two."), "theirs")
    google.add("document-in-hidden", "Plan", doc_json("One - two."), "not-visible")
    google.add("document-nowhere", "Plan", doc_json("One - two."))
    del google.metas["document-nowhere"]["parents"]
    google.add("document-at-top", "Plan", doc_json("One - two."))
    said = run(capsys, "check", "--all")[1]
    assert said.count("location: the top of the Drive") == 1
    assert "(outside My Drive)/Team Records/Plan" not in said  # nothing is unusual about it
    said = run(capsys, "check", "--folder", "(outside My Drive)")[1]
    assert "3 files checked" in said


# --- reports in Google Sheets ---


def test_the_finished_report_is_found_even_if_an_older_one_is_unfinished(google, capsys):
    google.fail["create", ""] = [committed(http_error(503))]
    listed = google._list
    late = iter([True] * 4)  # the search does not know the first one yet

    def list_late(q="", **more):
        if "drivenormReport" in q and next(late, False):
            return google._answer("list", "", {"files": []})
        return listed(q=q, **more)

    google._list = list_late
    run(capsys, "learn")
    assert run(capsys, "check", "--all", "--sheet")[0] == 0
    names = sorted(m["name"].startswith("INCOMPLETE") for m in google.made)
    assert names == [False, True]
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0 and "already saved" in said
    assert sorted(m["name"].startswith("INCOMPLETE") for m in google.made) == names


def test_a_report_that_someone_changed_is_left_alone_and_made_anew(google, capsys):
    google.change("document-number-003", doc_json("One\u2014two."))
    run(capsys, "check", "--all", "--sheet")
    (first,) = google.made
    del google.grids[first["id"]]["Findings"][1:]
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0 and "already" not in said and len(google.made) == 2
    assert google.grids[first["id"]]["Findings"][1:] == []
    new = next(m for m in google.made if m["id"] != first["id"])
    assert new["webViewLink"] in said and len(google.grids[new["id"]]["Findings"]) == 2
    assert "already" in run(capsys, "check", "--all", "--sheet")[1] and len(google.made) == 2


def test_every_column_is_read_back(google, capsys, monkeypatch):
    update = google._values_update

    def lossy(spreadsheetId, range, body, valueInputOption, **_):
        body = {"values": [r[:3] for r in body["values"]]}
        return update(spreadsheetId, range, body, valueInputOption)

    monkeypatch.setattr(google, "_values_update", lossy)
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 2 and "Run the same check again" in said
    assert google.made[0]["name"].startswith("INCOMPLETE")


# --- what the readers lost or counted twice ---


def office(save, name):
    out = io.BytesIO()
    save(out)
    kind, fmt = local.FORMATS[name[name.rfind(".") :]]
    facts = FileFacts("x", name, kind, fmt, path=name)
    return local.read_office(out.getvalue(), facts, 100)


def test_moved_text_in_word_is_counted_once():
    document = docx.Document()
    run_ = "<w:r><w:t>Wait\u2014go.</w:t></w:r>"
    for tag in ("moveFrom", "moveTo"):
        moved = f'<w:{tag} w:id="1" w:author="x">{run_}</w:{tag}>'
        document.element.body.insert(0, parse_xml(f"<w:p {nsdecls('w')}>{moved}</w:p>"))
    assert office(document.save, "a.docx").counts["dash"] == {"em dash": 1}


def test_a_formula_that_was_never_calculated_is_noted():
    book = openpyxl.Workbook()
    book.active["A1"], book.active["A2"] = "=1/0", "text"
    facts = office(book.save, "a.xlsx")
    assert facts.notes == [
        "Formulas without a saved result: 1. If they show an error, it was not seen"
    ]


def test_charts_and_newer_objects_in_slides_are_noted():
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    data = CategoryChartData()
    data.categories = ["A"]
    data.add_series("B", (1,))
    where = [Inches(n) for n in (1, 1, 3, 3)]
    slide.shapes.add_chart(XL_CHART_TYPE.PIE, *where, data)
    slide.shapes._spTree.append(
        parse_xml(
            '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility'
            '/2006" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            "<mc:Choice><a:t>Lost</a:t></mc:Choice></mc:AlternateContent>"
        )
    )
    assert office(deck.save, "a.pptx").notes == [
        "Slide 1: the text of a chart was not read",
        "Slide 1: the text of an equation or another newer object was not read",
    ]


def test_much_xml_is_refused_before_it_fills_the_memory(monkeypatch):
    monkeypatch.setattr(local, "MAX_XML", 200_000)
    book = openpyxl.Workbook()
    out = io.BytesIO()
    book.save(out)
    big = io.BytesIO()
    with zipfile.ZipFile(out) as old, zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            new.writestr(name, old.read(name))
        new.writestr("xl/media/photo.png", b"\x89PNG" + b"\0" * 300_000)  # pictures may be large
    facts = FileFacts("x", "a.xlsx", "sheet", "Excel", path="a.xlsx")
    local.read_office(big.getvalue(), facts, 100)
    with zipfile.ZipFile(big, "a", zipfile.ZIP_DEFLATED) as new:
        new.writestr("xl/worksheets/other.bin", b" " * 100 + b"<x/>" * 60_000)
    with pytest.raises(local.Unreadable, match="far more"):
        local.read_office(big.getvalue(), facts, 100)


# --- smaller ones ---


def test_a_few_google_files_do_not_make_an_office_file_unusual():
    files = [make(n) for n in range(2)] + [make(9, fmt="Word")]
    (found,) = compare(make(99, fmt="Word"), Baseline(Rules(), files))
    assert (found.level, found.advice) == ("info", "")


def test_a_file_moved_to_an_exempt_folder_no_longer_counts(google, capsys, tmp_path):
    google.change("document-number-013", doc_json("One\u2014two."))
    run(capsys, "learn")
    old = google.folder("Old")
    for n in range(3):
        google.metas[f"document-number-{n:03}"]["parents"] = [old]
    (tmp_path / "home/rules.toml").write_text('[[exempt]]\npath = "Old/*"\n', "utf-8")
    assert "10 of 10 comparable" in run(capsys, "check", "--all")[1]


@pytest.mark.parametrize(
    ("text", "hyphen"),
    [
        ("Call 555-0100", False),
        ("Call 555-1234", False),
        ("In 2026-01", False),
        ("ISBN 978-3", False),
        ("Score 5-05", False),
        ("Read pages 3-5", True),
        ("In 2025-2026", True),
        ("From 9:00-17:00", True),
        ("From 9:30-5:00", True),
        ("Wait - go", True),
    ],
)
def test_a_hyphen_counts_only_where_it_does_the_work_of_a_dash(text, hyphen):
    facts = make(1)
    scan_text(facts, text, "")
    assert ("dash" in facts.counts) == hyphen


@pytest.mark.parametrize(
    ("name", "numbered"),
    [
        ("Budget (2024)", False),
        ("Trip - 2024", False),
        ("Budget (2)", True),
        ("Trip - 24", True),
        ("Trip #2024", True),
    ],
)
def test_a_year_in_a_name_is_not_a_number_in_a_series(name, numbered):
    facts = FileFacts("x", name, "doc", "Google Doc", path=name)
    scan_name(facts)
    assert ("name numbering" in facts.counts) == numbered


def test_the_baseline_keeps_its_own_row_limit(google, capsys, tmp_path):
    run(capsys, "learn", "--max-rows", "5")
    out = tmp_path / "r.json"
    run(capsys, "check", "--all", "--max-rows", "50", "--json", out)
    data = json.loads(out.read_text("utf-8"))
    assert (data["baseline"]["max_rows"], data["max_rows"]) == (5, 50)


def test_a_file_on_the_computer_is_no_duplicate_of_one_in_the_drive():
    here = make(1, folder="", name="Plan.docx", fmt="Word")
    there = make(2, folder="", name="Plan.docx", fmt="Word")
    here.in_drive = False
    assert duplicate_names([here, there], Rules()) == []
    also = make(3, folder="", name="Plan.docx", fmt="Word")
    assert len(duplicate_names([here, there, also], Rules())) == 2


@pytest.mark.parametrize("mark", ["\u200f", "\u200e", "\u061c", "\u2028", "\u2029"])
def test_every_invisible_mark_that_moves_text_is_shown(mark):
    assert printable(f"a{mark}b") == f"a\\u{ord(mark):04x}b"


def test_an_exemption_for_one_check_leaves_the_others():
    rules = Rules(exemptions=[Exemption("T", ("font",))])
    files = [make(n, font="Georgia", dash="hyphen") for n in range(12)]
    odd = make(99, font="Arial", dash="em dash")
    assert set(flagged(odd, files, rules)) == {"dash"}
