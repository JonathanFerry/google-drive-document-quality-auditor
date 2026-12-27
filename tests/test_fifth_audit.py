"""Defects that an independent audit of version 0.4.0 found, and what belongs to them. Each
test failed on that version, unless its name says what has to stay as it was."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from drivenorm import drive
from drivenorm.facts import OUTSIDE, FileFacts
from drivenorm.normalize import google as writing
from drivenorm.normalize.book import Book
from drivenorm.normalize.models import Edit
from drivenorm.normalize.words import new_name
from drivenorm.text import scan_name
from tests import test_files
from tests.support import SHEET, http_error, run
from tests.test_files import GOOGLE, OLD, add_office, book, review
from tests.test_fourth_review import (
    BOOK_ID,
    DOC_ID,
    put,
    rule,
    stop_at,
    texts,
    type_in,
    unfinished,
)
from tests.test_normalize import apply, outcomes, touched
from tests.workspace import Cell, SimBook

home, world = test_files.home, test_files.world
SPACE = "\u00a0"
HIDDEN = rule("hidden character", "allowed = []")
GRID = rule("unused grid", "allowed = []")


# --- 1. what a formula gives after a change ----------------------------------


def model(sim):
    return Book(sim.book(), {t: sim.data(t) | {"rowsRead": sim.size[t]["ROWS"]} for t in sim.tabs})


def effects(old, new, formula, gives):
    """What is said when A1 changes from ``old`` to ``new`` and B1 is this formula.
    ``gives`` works out what Google shows in B1 from what is in A1."""
    result = Cell(lambda b: gives(b.shows("Log", (0, 0))), formula=formula, spilled=not formula)
    sim = SimBook({"Log": {(0, 0): Cell(old), (0, 1): result}})
    before = model(sim)
    edit = Edit("text", "100|0|0", 0, len(old), old, new)
    sim.tabs["Log"][0, 0].value = new
    after = model(sim)
    assert after.fingerprint == before.expected([edit])
    return after.side_effects(before, [edit])


@pytest.mark.parametrize("old, new, formula, gives", [
    (f"a{SPACE}b", "a b", '=IF(EXACT(A1,"a b"),"AB","A B")',
     lambda a: "AB" if a == "a b" else "A B"),
    (f"a{SPACE}b", "a b", '=VLOOKUP("a b",A:C,3,FALSE)',
     lambda a: "north east" if a == "a b" else "northeast"),
    ("—", "-", '=IF(A1="-","low - high","low — high")',
     lambda a: "low - high" if a == "-" else "low — high"),
    ("—", "-", '=IF(COUNTIF(A1,"-"),"-","—")', lambda a: a),
    ("a\u200bb", "ab", '=REPT(" ",LEN(A1))', lambda a: " " * len(a)),
    ("a — b", "a - b", '=SWITCH(A1,"a - b","yes ","yes")',
     lambda a: "yes " if a == "a - b" else "yes"),
    ("—", "-", "", lambda a: "x - y" if a == "-" else "x — y"),
    ("a — b", "a - b", '=IF(A1="a - b",NOW(),0)', lambda a: 46000.5 if a == "a - b" else 0),
], ids=["exact", "lookup", "comparison", "count", "length", "switch", "spilled",
        "volatile"])  # fmt: skip
def test_a_formula_that_answers_differently_is_never_taken_for_the_change(old, new, formula, gives):
    assert effects(old, new, formula, gives) == ["Log!B1"]


@pytest.mark.parametrize("formula, gives", [
    ("=A1", lambda a: a),
    ('="Range: "&A1&"."', lambda a: f"Range: {a}."),
    ('=CONCATENATE(A1," ",$A$1)', lambda a: f"{a} {a}"),
    ("=NOW()", lambda a: 46000.5 + len(a) % 2),
], ids=["shown", "joined", "concatenate", "clock"])  # fmt: skip
def test_a_formula_that_only_shows_the_changed_text_stays_allowed(formula, gives):
    assert effects("3 — 5", "3 -5", formula, gives) == []


def test_a_formula_that_shows_a_text_and_gets_another_one_is_noticed():
    """It is not enough that the characters would fit: it has to be the text of the cell."""
    seen = effects("3 — 5", "3 - 5", "=A1", lambda a: a if "—" in a else "3 -5")
    assert seen == ["Log!B1"]


def test_the_case_of_the_audit_is_put_back(world, home, capsys):
    exact = Cell(lambda b: "AB" if b.shows("Log", (0, 0)) == "a b" else "A B",
                 formula='=IF(EXACT(A1,"a b"),"AB","A B")')  # fmt: skip
    put(world, SimBook({"Log": {(0, 0): Cell(f"a{SPACE}b"), (0, 1): exact}}))
    review(world, home, capsys, HIDDEN)
    world.decide("Approve")
    code, said = apply(capsys)
    assert code == 1 and "the result of a formula changed (Log!B1)" in said
    assert world.content[BOOK_ID].shows("Log", (0, 0)) == f"a{SPACE}b"


# --- 2. deleting empty rows and columns --------------------------------------


def area(top, bottom, left=0, right=1):
    return {"sheetId": 100, "startRowIndex": top, "endRowIndex": bottom, "startColumnIndex": left,
            "endColumnIndex": right}  # fmt: skip


def custom(formula):
    return {"booleanRule": {"condition": {
        "type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": formula}]}}}  # fmt: skip


PIVOT = {"pivotTable": {"source": area(0, 1), "rows": []}}
STRUCTURES = {
    "conditional formatting": {"conditionalFormats": [{"ranges": [area(0, 10)]} | custom("=TRUE")]},
    "its formula": {"conditionalFormats": [{"ranges": [area(0, 1)]} | custom("=A$9>1")]},
    "a filter": {"basicFilter": {"range": area(0, 10)}},
    "a filter without an end": {"basicFilter": {"range": {"sheetId": 100}}},
    "the formula of a filter view": {"filterViews": [{"range": area(0, 1), "criteria": {
        "0": {"condition": {"type": "CUSTOM_FORMULA",
                            "values": [{"userEnteredValue": "=A1=A9"}]}}}}]},
    "data of a chart": {"charts": [{"chartId": 1, "spec": {"basicChart": {"series": [{"series": {
        "sourceRange": {"sources": [area(0, 9)]}}}]}}}]},
    "a protected area": {"protectedRanges": [{"range": area(0, 10)}]},
    "a table": {"tables": [{"range": area(0, 10)}]},
}  # fmt: skip


@pytest.mark.parametrize("what", STRUCTURES)
def test_rows_that_something_needs_are_never_deleted(world, home, capsys, what):
    sim = SimBook({"Log": {(0, c): Cell("x") for c in range(6)}}, rows=10, **STRUCTURES[what])
    put(world, sim)
    rows = [r for r in review(world, home, capsys, GRID) if r["Check"] == "unused grid"]
    assert [r["Operation"] for r in rows] == ["for you to do by hand"], rows


def test_a_chart_on_another_tab_can_need_the_rows():
    sim = SimBook({"Log": {(0, 0): Cell("x")}, "Charts": {(0, 0): Cell("y")}}, rows=10, columns=1)
    held = sim.book()
    held["sheets"][1]["charts"] = STRUCTURES["data of a chart"]["charts"]
    tabs = {t: sim.data(t) | {"rowsRead": 10} for t in sim.tabs}
    spot = next(s for s in Book(held, tabs).spots("unused grid", "empty rows", "")
                if s.where.startswith("Log"))  # fmt: skip
    assert not spot.edits and "chart" in spot.reason


def test_a_pivot_table_can_grow_into_the_rows():
    cells = {(0, 0): Cell("x"), (0, 2): Cell("y", more=PIVOT)}
    (spot,) = model(SimBook({"Log": cells}, rows=10, columns=3)).spots(
        "unused grid", "empty rows", "")  # fmt: skip
    assert not spot.edits and "pivot table" in spot.reason


def test_a_prepared_column_keeps_its_format():
    percent = {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0%"}}}
    cells = {(0, 0): Cell("x")} | {(r, 0): Cell(more=percent) for r in range(1, 10)}
    (spot,) = model(SimBook({"Log": cells}, rows=10, columns=1)).spots(
        "unused grid", "empty rows", "")  # fmt: skip
    assert not spot.edits


def test_a_rule_that_got_lost_with_the_rows_is_noticed(world, home, capsys, monkeypatch):
    kept_rule = {"conditionalFormats": [{"ranges": [area(0, 1)]} | custom("=TRUE")]}
    put(world, SimBook({"Log": {(0, c): Cell("x") for c in range(6)}}, rows=10, **kept_rule))
    review(world, home, capsys, GRID)
    world.decide("Approve")
    real = writing.edit

    def edit(*args):
        real(*args)
        world.content[BOOK_ID].extra.clear()

    monkeypatch.setattr(writing, "edit", edit)
    code, said = apply(capsys)
    assert code == 1 and "not verified" in outcomes(world)[0], said


# --- 3. conversions, and what is known after a write --------------------------


def converted(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")


CHANGES = {
    "its text": lambda w, fid: type_in(w, fid),
    "its folder": lambda w, fid: w.metas[fid].update(parents=["folder-Invoices"]),
    "its owner": lambda w, fid: w.metas[fid].update(ownedByMe=False),
    "its type": lambda w, fid: w.metas[fid].update(mimeType=SHEET),
    "its Drive": lambda w, fid: w.metas[fid].update(driveId="shared", parents=["elsewhere"]),
}


@pytest.mark.parametrize("what", CHANGES)
def test_a_resumed_conversion_checks_the_new_file_again(world, home, capsys, monkeypatch, what):
    converted(world, home, capsys)
    stop_at(monkeypatch, capsys, "trash", after=True)
    fid = unfinished(world)
    CHANGES[what](world, fid)
    code, said = apply(capsys)
    assert code == 1, said
    assert not any(o.startswith("applied and verified") for o in outcomes(world))
    assert not world.metas[fid].get("trashed")  # the only one that is left
    history = run(capsys, "history")[1]
    assert OLD in history and fid in history


def test_a_problem_while_looking_after_a_write_does_not_end_the_matter(
    world, home, capsys, monkeypatch
):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    real, times = writing.load, iter([False, True])

    def load(*args):
        if next(times, False):
            raise RuntimeError("something nobody thought of")
        return real(*args)

    monkeypatch.setattr(writing, "load", load)
    code, said = apply(capsys)
    assert code == 1 and world.content[DOC_ID].text == "a - b\n"
    assert "not verified" in outcomes(world)[0]
    code, said = apply(capsys)  # and it is looked at again, without a second change
    assert code == 0 and len(touched(world)) == 1, said


def test_a_refusal_while_looking_after_a_write_is_no_failure(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    world.before["docs batch", DOC_ID] = lambda: world.fail.update(
        {("doc", DOC_ID): [http_error(400)]})  # fmt: skip
    code, _ = apply(capsys)
    assert code == 1 and "not verified" in outcomes(world)[0]


def test_a_text_is_only_put_back_over_the_text_that_was_written(world, home, capsys, monkeypatch):
    count = Cell(lambda b: int(b.shows("Log", (0, 0)) == "Start — end"), formula="=COUNTIF(A1)")
    put(world, book(cells={(3, 3): count}))
    review(world, home, capsys)
    world.decide("Approve", Operation="replace text")
    real = writing.undo_texts

    def undo(*args):
        world.edit(BOOK_ID, lambda b: setattr(b.tabs["Log"][0, 0], "value", "My sentence"))
        return real(*args)

    monkeypatch.setattr(writing, "undo_texts", undo)
    code, said = apply(capsys)
    assert code == 1 and world.content[BOOK_ID].shows("Log", (0, 0)) == "My sentence", said


def test_a_conversion_that_vanishes_with_the_office_file_brings_that_back(
    world, home, capsys, monkeypatch
):
    converted(world, home, capsys)
    real = writing.trash

    def trash(writer, fid):
        real(writer, fid)
        if fid == OLD:
            world.metas[unfinished(world)]["trashed"] = True

    monkeypatch.setattr(writing, "trash", trash)
    code, _ = apply(capsys)
    assert code == 1 and not world.metas[OLD].get("trashed")


# --- 4. only files of your own, in your own part of the Drive -----------------


def theirs(world):
    """A folder of someone else that this account can open."""
    world.metas["folder-Theirs"] = {
        "id": "folder-Theirs", "name": "Theirs", "mimeType": drive.FOLDER,
        "ownedByMe": False}  # fmt: skip
    return "folder-Theirs"


OUT = {
    "in a folder of someone else": lambda w: {"parents": [theirs(w)]},
    "in a folder that can't be opened": lambda w: {"parents": ["folder-nobody-can-open"]},
    "without a folder": lambda w: {"parents": []},
    "in a shared drive": lambda w: {"driveId": "shared-drive-1"},
    "of someone else": lambda w: {"ownedByMe": False},
    "in the trash": lambda w: {"trashed": True},
}


@pytest.mark.parametrize("where", OUT)
def test_a_file_outside_counts_nowhere(world, home, capsys, where):
    put(world, texts("a — b"))
    world.metas[DOC_ID] |= OUT[where](world)
    code, said = run(capsys, "learn")
    assert code == 0 and "Baseline of 12 files" in said, said
    assert "12 files checked" in run(capsys, "check", "--all")[1]
    for command in (("check", DOC_ID), ("review", DOC_ID)):
        code, said = run(capsys, *command)
        assert code == 2 and "a — b" not in said, said
    assert ("doc", DOC_ID) not in world.calls


def test_there_is_no_way_around_the_limit(world, home, capsys):
    put(world, texts("a — b"))
    world.metas[DOC_ID]["ownedByMe"] = False
    try:
        code, _ = run(capsys, "check", DOC_ID, "--shared")
    except SystemExit as stop:
        code = stop.code
    assert code == 2 and ("doc", DOC_ID) not in world.calls


def test_a_shortcut_counts_as_the_file_it_leads_to(world, home, capsys):
    put(world, texts("a — b"))
    run(capsys, "learn")
    world.metas["shortcut-to-the-file"] = {
        "id": "shortcut-to-the-file", "name": "Plan", "ownedByMe": True, "parents": ["root"],
        "mimeType": "application/vnd.google-apps.shortcut",
        "shortcutDetails": {"targetId": DOC_ID}}  # fmt: skip
    (home / "rules.toml").write_text(test_files.RULES.format(""), "utf-8")
    assert "em dash" in run(capsys, "check", "shortcut-to-the-file")[1]
    world.metas[DOC_ID]["ownedByMe"] = False
    code, said = run(capsys, "check", "shortcut-to-the-file")
    assert code == 2 and "em dash" not in said


def test_your_own_file_that_you_share_still_counts(world, home, capsys):
    put(world, texts("a — b"))
    world.metas[DOC_ID]["shared"] = True
    assert len(review(world, home, capsys)) == 1


MOVED = OUT | {"in a folder that left": lambda w: (
    w.metas["folder-Notes"].update(parents=[theirs(w)]) or {}),
    "in another folder of yours": lambda w: {"parents": ["folder-Invoices"]}}  # fmt: skip


@pytest.mark.parametrize("where", MOVED)
def test_a_file_that_left_after_the_approval_is_not_changed(world, home, capsys, where):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    world.metas[DOC_ID] |= MOVED[where](world)
    code, said = apply(capsys)
    assert code == 1 and world.content[DOC_ID].text == "a — b\n", said
    assert touched(world) == []


def test_what_an_earlier_version_learned_outside_is_forgotten(world, home, capsys):
    run(capsys, "learn")
    (path,) = home.glob("accounts/*/drive.sqlite")
    odd = FileFacts("file-from-outside", "Odd", "doc", "Google Doc", path=f"{OUTSIDE}/Odd")
    odd.add("font", "Papyrus", 5)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO baseline VALUES (?, ?, ?)", (odd.file_id, odd.path, odd.to_json()))
        db.execute(
            "INSERT INTO files VALUES (?, 'Odd', ?, 'Google Doc', '', '', '', 'complete', '', '', "
            "?, '[]')", (odd.file_id, odd.path, odd.to_json()))  # fmt: skip
        info = json.loads(db.execute("SELECT value FROM info WHERE key = 'baseline'").fetchone()[0])
        info["files"] += 1
        db.execute("UPDATE info SET value = ? WHERE key = 'baseline'", (json.dumps(info),))
        info["facts_version"] = 5
        db.execute("UPDATE info SET value = ? WHERE key = 'baseline'", (json.dumps(info),))
    code, said = run(capsys, "check", "--all")
    assert code == 2 and "learn --refresh" in said
    assert run(capsys, "learn", "--refresh")[0] == 0
    said = run(capsys, "baseline")[1]
    assert "Baseline of 12 files" in said and "Papyrus" not in said


# --- 6. names ----------------------------------------------------------------


def name_facts(name):
    facts = FileFacts("", name, "doc", "Google Doc")
    scan_name(facts)
    return {k: list(v) for k, v in facts.counts.items()}


@pytest.mark.parametrize("name", ["Series - #1", "Series#1", "Series – #1", "Series #1"])
def test_only_one_way_to_number_a_series_is_the_usual_one(name):
    (found,) = name_facts(name)["name numbering"]
    assert (found == "#1") == (name == "Series #1")
    fixes = [("name numbering", found, "#1")] if found != "#1" else []
    assert new_name(name, fixes, google=True)[0] == "Series #1"


@pytest.mark.parametrize(
    "name", ["Quiz: Part 1", "Boeing 737", "Plan 2026", "Windows 11", "Learning C#"]
)
def test_an_ordinary_number_belongs_to_the_title(name):
    assert "name numbering" not in name_facts(name)


def test_a_rule_and_a_habit_do_not_compete_for_the_same_new_name(world, home, capsys):
    """Both ask for "Report #4". That is one change of one file, not two files of one name."""
    for n in range(20, 34):
        world.add(f"document-of-a-series-{n}", f"Report #{n}", texts("fine"), "folder-Notes")
    world.add("document-numbered-otherwise", "Report (4)", texts("fine"), "folder-Notes")
    rows = review(world, home, capsys, rule("name numbering", 'forbidden = ["(1)"]\nuse = "#1"'))
    (row,) = [r for r in rows if r["File"] == "Report (4)"]
    assert (row["Operation"], row["Proposed"]) == ("rename the file", "Report #4")
