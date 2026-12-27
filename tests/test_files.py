"""Names, folders, spreadsheets, presentations, and Office files that become Google files."""

from __future__ import annotations

import io
import re

import docx
import openpyxl
import pptx
import pytest
from docx.shared import Pt
from PIL import Image
from pptx.util import Inches

from drivenorm.normalize import google as writing
from tests.support import DOC, DOCX, SHEET, SLIDES, committed, http_error, run
from tests.test_edits import deck_facts
from tests.test_normalize import BODY, LOST, apply, code_of, outcomes, touched
from tests.workspace import (
    PPTX,
    XLSX,
    Cell,
    Para,
    SimBook,
    SimDeck,
    SimDoc,
    Workspace,
    look,
    sign_in,
)

RULES = """
[[rule]]
feature = "dash"
allowed = ["hyphen"]

[[rule]]
feature = "font"
allowed = ["Georgia"]
{}
"""
GOOGLE = "convert"
ALL = 37  # 12 of each kind, and the Office file


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def world(home, monkeypatch):
    google = Workspace()
    google.folder("Notes")
    google.folder("Invoices")
    sign_in(monkeypatch, home, google)
    for n in range(12):
        google.add(f"document-number-{n:03}", f"Day #{n}",
                   SimDoc(Para.of((f"Entry {n} - fine.", BODY))), "folder-Notes")  # fmt: skip
    return google


def review(google, home, capsys, rules="", *args):
    if rules == GOOGLE:  # that Office files are unusual is learned, so the Drive needs a habit
        rules, args = "", args or ("--all",)
        for n in range(12):
            google.add(f"spreadsheet-no-{n:03}", f"Log #{n + 100}", book(cells={}, plain=True),
                       "folder-Notes", SHEET)  # fmt: skip
            deck = SimDeck([[Para.of((f"Text {n}", look("Georgia")))]])
            google.add(f"presentation-no-{n:03}", f"Talk #{n + 100}", deck, "folder-Notes", SLIDES)
    (home / "rules.toml").write_text(RULES.format(rules), "utf-8")
    code, said = run(capsys, "learn")
    assert code == 0, said
    google.writes.clear()
    code, said = run(capsys, "review", *(args or ("--all", "--rules-only")))
    assert code == 0, said
    assert touched(google) == []
    return google.rows()


def approve_all(google, capsys):
    google.decide("Approve")
    return apply(capsys)


# --- names ------------------------------------------------------------------

NAMES = """
[[rule]]
feature = "name separator"
allowed = ["colon"]

[[rule]]
feature = "name marker"
forbidden = ["*"]
"""


def test_a_new_name_for_the_same_file(world, home, capsys):
    world.add("document-to-rename", "Plan - 2026*", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    (row,) = review(world, home, capsys, NAMES)
    assert (row["Now"], row["Proposed"], row["Operation"]) == (
        "Plan - 2026*", "Plan: 2026", "rename the file")  # fmt: skip
    code, said = approve_all(world, capsys)
    assert code == 0, said
    meta = world.metas["document-to-rename"]
    assert meta["name"] == "Plan: 2026" and meta["parents"] == ["folder-Notes"]


def test_a_name_that_is_taken_is_left_to_the_person(world, home, capsys):
    text = SimDoc(Para.of(("x", BODY)))
    world.add("document-to-rename", "Plan - 2026", text, "folder-Notes")
    world.add("document-in-the-way", "Plan: 2026", text, "folder-Notes")
    (row,) = [r for r in review(world, home, capsys, NAMES) if r["Check"] == "name separator"]
    assert row["Operation"] == "for you to do by hand" and "already called" in row["Please note"]


def test_two_files_that_would_get_the_same_name(world, home, capsys):
    text = SimDoc(Para.of(("x", BODY)))
    world.add("document-to-rename", "Plan - 2026", text, "folder-Notes")
    world.add("document-the-second", "Plan - 2026*", text, "folder-Notes")
    rows = review(world, home, capsys, NAMES)
    assert {r["Operation"] for r in rows} == {"for you to do by hand"}


def test_a_name_that_is_taken_since_the_review(world, home, capsys):
    text = SimDoc(Para.of(("x", BODY)))
    world.add("document-to-rename", "Plan - 2026", text, "folder-Notes")
    review(world, home, capsys, NAMES)
    world.add("document-in-the-way", "Plan: 2026", text, "folder-Notes")
    code, _ = approve_all(world, capsys)
    assert code == 1 and touched(world) == [] and outcomes(world)[0].startswith("conflict")


@pytest.mark.parametrize("error", [None, committed(LOST), committed(http_error(500))])
def test_a_renamed_or_moved_file_is_not_touched_twice(world, home, capsys, error):
    world.add("document-to-rename", "Plan - 2026", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    review(world, home, capsys, NAMES)
    if error:
        world.fail["update", "document-to-rename"] = [error]
    code, said = approve_all(world, capsys)
    assert code == 0, said
    assert world.metas["document-to-rename"]["name"] == "Plan: 2026"


def test_a_file_that_was_renamed_since(world, home, capsys):
    world.add("document-to-rename", "Plan - 2026", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    review(world, home, capsys, NAMES)
    world.metas["document-to-rename"]["name"] = "Something - else"
    code, _ = approve_all(world, capsys)
    assert code == 1 and touched(world) == [] and "another name" in outcomes(world)[0]


# --- folders ----------------------------------------------------------------

PLACE = """
[[place]]
name = "Invoice*"
folder = "Invoices"
"""


def test_a_file_moves_to_its_folder(world, home, capsys):
    world.add("document-to-move-it", "Invoice 7", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    (row,) = review(world, home, capsys, PLACE)
    assert (row["Now"], row["Proposed"]) == ("Notes", "Invoices")
    code, said = approve_all(world, capsys)
    assert code == 0, said
    assert world.metas["document-to-move-it"]["parents"] == ["folder-Invoices"]


def test_a_move_that_would_change_who_can_open_the_file(world, home, capsys):
    world.add("document-to-move-it", "Invoice 7", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    world.metas["folder-Invoices"]["shared"] = True
    (row,) = review(world, home, capsys, PLACE)
    assert "is shared" in row["Please note"] and row["Operation"] == "for you to do by hand"


@pytest.mark.parametrize("event, why", [
    (lambda w: w.metas["folder-Invoices"].update(shared=True), "is shared"),
    (lambda w: w.metas["document-to-move-it"].update(parents=["root"]), "another folder"),
    (lambda w: w.metas["folder-Invoices"].update(trashed=True), "cannot be opened"),
    (lambda w: w.add("document-in-the-way", "Invoice 7", None, "folder-Invoices"), "already"),
])  # fmt: skip
def test_a_move_is_looked_at_again_before_it_is_made(world, home, capsys, event, why):
    world.add("document-to-move-it", "Invoice 7", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    review(world, home, capsys, PLACE)
    event(world)
    code, _ = approve_all(world, capsys)
    assert code == 1 and touched(world) == [] and why in outcomes(world)[0]


def test_a_folder_that_does_not_exist_or_exists_twice(world, home, capsys):
    world.add("document-to-move-it", "Invoice 7", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    world.metas["folder-second"] = world.metas["folder-Invoices"] | {"id": "folder-second"}
    (row,) = review(world, home, capsys, PLACE)
    assert "more than one folder" in row["Please note"]
    run(capsys, "review", "--give-up")
    (row,) = review(world, home, capsys, PLACE.replace('"Invoices"', '"Nowhere"'))
    assert "no folder of that name" in row["Please note"]


def test_a_file_can_be_changed_renamed_and_moved_at_once(world, home, capsys):
    world.add(
        "document-with-all", "Invoice - May", SimDoc(Para.of(("a — b", BODY))), "folder-Notes"
    )
    rows = review(world, home, capsys, NAMES + PLACE)
    assert len(rows) == 3
    code, said = approve_all(world, capsys)
    assert code == 0, said
    meta = world.metas["document-with-all"]
    assert (meta["name"], meta["parents"]) == ("Invoice: May", ["folder-Invoices"])
    assert world.content["document-with-all"].text == "a - b\n"


# --- spreadsheets and presentations -----------------------------------------


def book(plain=False, **more):
    if plain:
        return SimBook({"Log": {(0, 0): Cell("Start"), (1, 0): Cell(12)}})
    return SimBook({"Log": {
        (0, 0): Cell("Start — end"), (1, 0): Cell("Ada — x", "Arial"), (2, 0): Cell(12, "Arial"),
        (0, 1): Cell(lambda b: b.shows("Log", (0, 0)), formula="=A1"),
        **more.pop("cells", {})}}, **more)  # fmt: skip


def test_a_spreadsheet_is_changed_in_place(world, home, capsys):
    world.add("spreadsheet-to-change", "Log #1", book(), "folder-Notes", SHEET)
    rows = review(world, home, capsys)
    assert {r["Where"] for r in rows if r["Check"] == "dash" and r["Proposed"]} == {
        "Log!A1", "Log!A2"}  # fmt: skip
    (formula,) = [r for r in rows if r["Operation"] == "for you to do by hand"]
    assert "a formula makes this text" in formula["Please note"]
    world.decide("Approve")
    world.decide("Done manually", Operation="for you to do by hand")
    code, said = apply(capsys)
    assert code == 0, said  # the formula shows the new text by itself
    sim = world.content["spreadsheet-to-change"]
    assert sim.shows("Log", (0, 0)) == sim.shows("Log", (0, 1)) == "Start - end"
    assert sim.tabs["Log"][0, 1].formula == "=A1"
    assert {c.font for c in sim.tabs["Log"].values()} <= {"Georgia", None}


def test_a_formula_that_compares_the_text_gets_it_back(world, home, capsys):
    count = Cell(lambda b: int(b.shows("Log", (0, 0)) == "Start — end"), formula='=COUNTIF(A1,"…")')
    world.add("spreadsheet-to-change", "Log #1", book(cells={(3, 3): count}), "folder-Notes", SHEET)
    review(world, home, capsys)
    world.decide("Approve", Operation="replace text")
    world.decide("Approve", Operation="change formatting")
    code, said = apply(capsys)
    assert code == 1 and "the result of a formula changed (Log!D4)" in said
    sim = world.content["spreadsheet-to-change"]
    assert sim.shows("Log", (0, 0)) == "Start — end" and sim.shows("Log", (3, 3)) == 1
    assert {c.font for c in sim.tabs["Log"].values()} <= {"Georgia", None}  # this could stay
    assert sum(o == "applied and verified" for o in outcomes(world)) == 1


def test_a_crash_does_not_hide_that_a_formula_changed(world, home, capsys, monkeypatch):
    count = Cell(lambda b: int(b.shows("Log", (0, 0)) == "Start — end"), formula='=COUNTIF(A1,"…")')
    world.add("spreadsheet-to-change", "Log #1", book(cells={(3, 3): count}), "folder-Notes", SHEET)
    review(world, home, capsys)
    world.decide("Approve", Operation="replace text")
    real = writing.edit

    def crash(*args):
        real(*args)
        raise KeyboardInterrupt

    monkeypatch.setattr(writing, "edit", crash)
    code = code_of(run(capsys, "preview")[1])
    assert run(capsys, "apply", "--confirm", code)[0] == 130
    monkeypatch.setattr(writing, "edit", real)
    code, said = apply(capsys)
    assert code == 1 and "the result of a formula is not what it had to be" in said
    assert "not verified" in said


@pytest.mark.parametrize("error", [committed(LOST), LOST, committed(http_error(502))])
def test_a_lost_answer_for_a_spreadsheet(world, home, capsys, error):
    world.add("spreadsheet-to-change", "Log #1", book(), "folder-Notes", SHEET)
    review(world, home, capsys)
    world.decide("Reject", Operation="for you to do by hand")
    world.decide("Approve", Operation="replace text")
    world.decide("Approve", Operation="change formatting")
    world.fail["batch", "spreadsheet-to-change"] = [error]
    code, said = apply(capsys)
    assert code == 0, said
    assert touched(world) == [("batch", "spreadsheet-to-change")]


def test_someone_who_types_while_a_spreadsheet_is_changed_is_noticed(world, home, capsys):
    """Google cannot refuse a change of a spreadsheet that is no longer the same."""
    world.add("spreadsheet-to-change", "Log #1", book(), "folder-Notes", SHEET)
    review(world, home, capsys)
    world.decide("Approve", Operation="replace text")
    fid = "spreadsheet-to-change"
    world.before["batch", fid] = lambda: world.edit(
        fid, lambda b: b.tabs["Log"].update({(5, 5): Cell("typed")}))  # fmt: skip
    code, said = apply(capsys)
    assert code == 1 and "not exactly as expected" in said
    assert world.content[fid].shows("Log", (5, 5)) == "typed"


def test_a_presentation_is_changed_in_place(world, home, capsys):
    odd = look("Comic Sans MS")
    deck = SimDeck([[Para.of(("Title — one", odd))], [Para.of(("Text", look("Georgia")))]])
    world.add("presentation-to-change", "Talk #1", deck, "folder-Notes", SLIDES)
    review(world, home, capsys)
    code, said = approve_all(world, capsys)
    assert code == 0, said
    after = world.content["presentation-to-change"]
    assert after.text == "Title - one\nText\n"
    assert set(deck_facts(after).counts["font"]) == {"Georgia"}


# --- Office files -----------------------------------------------------------


def saved(thing):
    out = io.BytesIO()
    thing.save(out)
    return out.getvalue()


def word(*extra, more=None):
    d = docx.Document()
    for text in ("Start — end", "Plain text", *extra):
        run_ = d.add_paragraph().add_run(text)
        run_.font.name, run_.font.size = "Georgia", Pt(12)
    title = d.add_heading(level=1).add_run("A heading")
    title.font.name = "Georgia"
    table = d.add_table(2, 2)
    for n, c in enumerate(c for row in table.rows for c in row.cells):
        run_ = c.paragraphs[0].add_run(f"cell {n}")
        run_.font.name, run_.font.size = "Georgia", Pt(12)
    if more:
        more(d)
    return saved(d)


def excel(more=None):
    b = openpyxl.Workbook()
    tab = b.active
    tab.title = "Log"
    for n, value in enumerate(["Start — end", 5, 2.5, True, "text"], 1):
        tab.cell(n, 1, value).font = openpyxl.styles.Font(name="Georgia", size=10)
    if more:
        more(b)
    return saved(b)


def powerpoint(more=None):
    p = pptx.Presentation()
    slide = p.slides.add_slide(p.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
    run_ = box.text_frame.paragraphs[0].add_run()
    run_.text, run_.font.name = "Start — end", "Georgia"
    if more:
        more(slide)
    return saved(p)


OFFICE = {"Report #1.docx": (DOCX, word, DOC), "Log #1.xlsx": (XLSX, excel, SHEET),
          "Talk #1.pptx": (PPTX, powerpoint, SLIDES)}  # fmt: skip
OLD = "office-file-to-convert"


def add_office(google, name="Report #1.docx", data=None, **more):
    mime, make, _ = OFFICE[name]
    google.add(OLD, name, data or make(), "folder-Notes", mime, **more)


def convert_row(rows):
    (row,) = [r for r in rows if r["Check"] == "file format"]
    return row


@pytest.mark.parametrize("name", OFFICE)
def test_an_office_file_becomes_one_google_file(world, home, capsys, name):
    add_office(world, name, description="Mine", starred=True)
    rows = review(world, home, capsys, GOOGLE)
    row = convert_row(rows)
    assert row["Operation"] == "convert to a Google file" and "new link" in row["Please note"]
    (dash,) = [r for r in rows if r["Check"] == "dash"]
    assert "converted file" in dash["Please note"]
    code, said = approve_all(world, capsys)
    assert code == 0, said
    plain = name.rpartition(".")[0]
    assert world.metas[OLD]["trashed"] and name not in world.active
    new = world.active[plain]
    assert new["mimeType"] == OFFICE[name][2] and new["parents"] == ["folder-Notes"]
    assert new["description"] == "Mine" and new["starred"]
    assert "Start - end" in world.content[new["id"]].text
    assert len(world.active) == ALL
    history = run(capsys, "history")[1]
    assert f"{OLD}  {new['id']}  finished" in history
    # The next scan reads the new file like any other.
    assert "nothing to propose" in run(capsys, "review", "--all")[1]


def test_without_approval_of_the_conversion_nothing_in_the_file_is_changed(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve", Check="dash")
    said = run(capsys, "preview")[1]
    assert "wait for a conversion that is not approved" in said
    code, _ = apply(capsys)
    assert code == 1 and touched(world) == [] and len(world.active) == ALL


def test_without_a_rule_about_formats_office_files_stay(world, home, capsys):
    add_office(world)
    (row,) = review(world, home, capsys)
    assert row["Operation"] == "for you to do by hand" and "Convert it" in row["Please note"]


def picture(d):
    out = io.BytesIO()
    Image.new("RGB", (4, 4)).save(out, "PNG")
    out.seek(0)
    d.add_picture(out)


def tracked(d):
    d.paragraphs[0]._p.append(docx.oxml.parse_xml(
        '<w:ins xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" w:id="1" '
        'w:author="x"><w:r><w:t>new</w:t></w:r></w:ins>'))  # fmt: skip


def chart(b):
    c = openpyxl.chart.BarChart()
    c.add_data(openpyxl.chart.Reference(b.active, min_col=1, min_row=2, max_row=3))
    b.active.add_chart(c, "D1")


def rule(b):
    b.active.conditional_formatting.add(
        "A1:A5", openpyxl.formatting.rule.CellIsRule(operator="equal", formula=["5"]))  # fmt: skip


def formula(b):
    b.active["B1"] = "=A2+1"  # saved without a result


def notes(slide):
    slide.notes_slide.notes_text_frame.text = "Say this"


@pytest.mark.parametrize("name, data, why", [
    ("Report #1.docx", lambda: word(more=picture), "pictures"),
    ("Report #1.docx", lambda: word(more=tracked), "tracked changes"),
    ("Log #1.xlsx", lambda: excel(chart), "charts"),
    ("Log #1.xlsx", lambda: excel(rule), "conditional formatting"),
    ("Log #1.xlsx", lambda: excel(formula), "Formulas without"),
    ("Talk #1.pptx", lambda: powerpoint(notes), "speaker notes"),
])  # fmt: skip
def test_a_file_that_could_lose_something_is_kept(world, home, capsys, name, data, why):
    add_office(world, name, data())
    row = convert_row(review(world, home, capsys, GOOGLE))
    assert row["Operation"] == "for you to do by hand" and why in row["Please note"]


@pytest.mark.parametrize("change, why", [
    ({"shared": True}, "shared"),
    ({"capabilities": {"canTrash": False}}, "does not allow"),
])  # fmt: skip
def test_a_file_that_cannot_be_replaced_is_kept(world, home, capsys, change, why):
    add_office(world, **change)
    assert why in convert_row(review(world, home, capsys, GOOGLE))["Please note"]


def test_a_file_with_comments_is_kept(world, home, capsys):
    add_office(world)
    world.notes[OLD] = {"c": "x"}
    assert "comments" in convert_row(review(world, home, capsys, GOOGLE))["Please note"]


def kept(google):
    """The Office file is there, and nothing else that the tool made of it."""
    return not google.metas[OLD].get("trashed") and len(google.active) == ALL


def spoil(kind):
    def change(meta, made):
        body = made.tabs[0][1][""]
        if kind == "text":
            del body[1]
        elif kind == "font":
            for c in body[0].chars:
                c[1]["weightedFontFamily"]["fontFamily"] = "Arial"
        elif kind == "table":
            del body[-1].rows[1]
        elif kind == "heading":
            body[2].kind = "HEADING_2"
        elif kind == "folder":
            meta["parents"] = ["root"]

    return change


@pytest.mark.parametrize("kind", ["text", "font", "table", "heading", "folder"])
def test_a_conversion_that_lost_something_is_thrown_away(world, home, capsys, kind):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.edited = spoil(kind)
    code, said = approve_all(world, capsys)
    assert code == 1 and "The Office file was kept" in said, said
    assert kept(world)


@pytest.mark.parametrize("spoiled", ["value", "tab", "font", "formula"])
def test_a_spreadsheet_that_lost_something_is_thrown_away(world, home, capsys, spoiled):
    add_office(world, "Log #1.xlsx")
    review(world, home, capsys, GOOGLE)

    def change(meta, made):
        cell = made.tabs["Log"][1, 0]
        if spoiled == "value":
            cell.value = 6
        elif spoiled == "font":
            cell.font = "Arial"
        elif spoiled == "formula":
            cell.formula, cell.value = "=5", lambda _: 5
        else:
            made.tabs["More"] = {}
            made.ids["More"] = 7
            made.size["More"] = dict(made.size["Log"])
            made.heights |= {("More", r): 21 for r in range(made.size["More"]["ROWS"])}
            made.widths |= {("More", c): 100 for c in range(made.size["More"]["COLUMNS"])}

    world.edited = change
    code, said = approve_all(world, capsys)
    assert code == 1 and "The Office file was kept" in said, said
    assert kept(world)


@pytest.mark.parametrize("error", [committed(LOST), LOST, committed(http_error(500)),
                                   http_error(503)])  # fmt: skip
def test_a_lost_answer_never_makes_two_copies(world, home, capsys, error):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.fail["create", ""] = [error]
    code, said = approve_all(world, capsys)
    assert code == 0, said
    assert world.metas[OLD]["trashed"] and len(world.active) == ALL


def test_google_refuses_the_conversion(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.fail["create", ""] = [http_error(400)]
    code, said = approve_all(world, capsys)
    assert code == 1 and "The Office file was kept" in said and kept(world)


def test_google_does_not_let_the_old_file_go(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.fail["update", OLD] = [http_error(403)]
    code, said = approve_all(world, capsys)
    assert code == 1 and "did not let" in said and kept(world)


@pytest.mark.parametrize("step", ["stage", "raw", "edit", "trash", "unveil"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_conversion_that_was_interrupted_goes_on(world, home, capsys, monkeypatch, step, when):
    """Wherever it stops: there is always one good file, and in the end exactly one."""
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    code = code_of(run(capsys, "preview")[1])
    real = getattr(writing, step)

    def crash(*args):
        if when == "after":
            real(*args)
        raise KeyboardInterrupt

    monkeypatch.setattr(writing, step, crash)
    assert run(capsys, "apply", "--confirm", code)[0] == 130
    monkeypatch.setattr(writing, step, real)
    names = set(world.active)
    if "Report #1.docx" not in names:  # then the other one is complete
        (new,) = [m for m in world.active.values() if "Report #1" in m["name"]]
        assert "Start - end" in world.content[new["id"]].text
    # A scan in between does not take the unfinished file for one of the person's.
    said = run(capsys, "check", "--all")[1]
    assert "37 files checked" in said or "36 files checked" in said
    code, said = apply(capsys)
    assert code == 0, said
    assert world.metas[OLD]["trashed"]
    assert len(world.active) == ALL
    assert "Start - end" in world.content[world.active["Report #1"]["id"]].text


def test_an_office_file_that_changed_since_is_kept(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    add_office(world, data=word("One more"))
    code, said = approve_all(world, capsys)
    assert code == 1 and touched(world) == [] and kept(world)
    assert "out of date" in said


def test_an_office_file_that_changes_during_the_conversion_is_kept(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    new = word("One more")
    world.edited = lambda *_: add_office(world, data=new)
    code, said = approve_all(world, capsys)
    assert code == 1, said
    assert kept(world) and world.content[OLD] == new


def test_a_converted_file_that_someone_changed_is_never_thrown_away(
    world, home, capsys, monkeypatch
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    code = code_of(run(capsys, "preview")[1])
    real = writing.trash
    monkeypatch.setattr(writing, "trash", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
    assert run(capsys, "apply", "--confirm", code)[0] == 130
    monkeypatch.setattr(writing, "trash", real)
    (fid,) = [i for i, m in world.metas.items() if m["name"].startswith("CONVERTING")]
    world.edit(fid, lambda d: d.tabs[0][1][""].append(Para.of("My new work")))
    code, said = apply(capsys)
    assert code == 1 and "someone changed the converted file" in said
    assert not world.metas[OLD].get("trashed") and not world.metas[fid].get("trashed")


def test_a_google_file_of_the_same_name_is_in_the_way(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.add("document-in-the-way", "Report #1", SimDoc(Para.of("x")), "folder-Notes")
    code, said = approve_all(world, capsys)
    assert code == 1 and "already called" in said
    assert not world.metas[OLD].get("trashed") and touched(world) == []


def test_rejecting_a_conversion_keeps_the_file_and_is_remembered(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Reject")
    assert apply(capsys)[0] == 0
    assert kept(world)
    assert "nothing to propose" in run(capsys, "review", "--all")[1]
    add_office(world, data=word("One more"))  # another file now
    world._touch(OLD)
    assert run(capsys, "review", "--all")[0] == 0
    assert convert_row(world.rows())
    assert not re.search("Traceback", run(capsys, "history")[1])


# --- more that can stand in the way ------------------------------------------


def test_the_notes_of_an_excel_import_go_and_own_words_stay(world, home, capsys):
    left = "Imported from Microsoft Excel"
    cells = {(6, 0): Cell("a", note=left), (7, 0): Cell("b", note=f"{left}\nAsk Ada first")}
    world.add("spreadsheet-to-change", "Log #1", book(cells=cells), "folder-Notes", SHEET)
    rule = '[[rule]]\nfeature = "import note"\nallowed = []'
    rows = [r for r in review(world, home, capsys, rule) if r["Check"] == "import note"]
    assert [(r["Where"], r["Proposed"]) for r in rows] == [("Log!A7", "(no note)"),
        ("Log!A8", "Ask Ada first")]  # fmt: skip
    code, said = approve_all(world, capsys)
    assert code == 1 and "1 pending" in said  # a dash in a formula, which is another matter
    tab = world.content["spreadsheet-to-change"].tabs["Log"]
    assert not tab[6, 0].note and tab[7, 0].note == "Ask Ada first"


def test_an_unusual_name_can_be_put_right(world, home, capsys):
    world.add("document-to-rename", "Day - 77", SimDoc(Para.of(("x", BODY))), "folder-Notes")
    rows = review(world, home, capsys, "", "--all")
    (row,) = [r for r in rows if r["Operation"] == "rename the file"]
    assert row["Proposed"] == "Day #77"
    code, said = approve_all(world, capsys)
    assert code == 0, said
    assert world.metas["document-to-rename"]["name"] == "Day #77"


@pytest.mark.parametrize("rules, name", [(NAMES, "Plan - 2026"), (PLACE, "Invoice 7")])
def test_google_refuses_a_new_name_or_folder(world, home, capsys, rules, name):
    world.add("document-refused", name, SimDoc(Para.of(("x", BODY))), "folder-Notes")
    review(world, home, capsys, rules)
    world.fail["update", "document-refused"] = [http_error(403)]
    code, _ = approve_all(world, capsys)
    assert code == 1 and "Google answered 403" in outcomes(world)[0]
    assert world.metas["document-refused"]["name"] == name


def outside(d):
    d.part.relate_to("https://example.test/x.png", "http://schemas.openxmlformats.org/"
                     "officeDocument/2006/relationships/image", is_external=True)  # fmt: skip


def test_content_from_outside_the_file_is_not_converted(world, home, capsys):
    add_office(world, data=word(more=outside))
    row = convert_row(review(world, home, capsys, GOOGLE))
    assert "content from outside the file" in row["Please note"]


def test_an_incomplete_download_is_not_converted(world, home, capsys):
    add_office(world)
    world.metas[OLD]["md5Checksum"] = "0" * 32
    row = convert_row(review(world, home, capsys, GOOGLE))
    assert "not the whole file" in row["Please note"]
