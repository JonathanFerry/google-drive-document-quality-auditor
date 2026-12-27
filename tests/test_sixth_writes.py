"""Defects in writing, checking and converting that reviews of 0.5.0 found before its release."""

from __future__ import annotations

import io
import json
import re
import time
import zipfile

import openpyxl
import pytest

from drivenorm import drive
from drivenorm.normalize import google as writing
from drivenorm.normalize.book import _rewritten, _spills
from drivenorm.normalize.models import Edit
from drivenorm.normalize.words import Change, instances
from tests import test_files
from tests.support import committed, http_error, run
from tests.test_fifth_audit import (
    GRID,
    HIDDEN,
    SPACE,
    area,
    converted,
    model,
    put,
    review,
    rule,
    stop_at,
    texts,
    theirs,
    unfinished,
)
from tests.test_files import GOOGLE, NAMES, OLD, PLACE, add_office
from tests.test_fourth_review import BOOK_ID, DOC_ID
from tests.test_normalize import apply, code_of, outcomes, touched
from tests.workspace import Cell, SimBook

home, world = test_files.home, test_files.world


def when_applying(capsys, hook):
    """``hook`` happens after the preview."""
    code = code_of(run(capsys, "preview")[1])
    hook()
    return run(capsys, "apply", "--confirm", code)


def active(world, name):
    return [m for m in world.metas.values() if name in m["name"] and not m.get("trashed")]


# --- only one of two files is left, and it is the right one ------------------


def test_an_office_file_with_new_work_does_not_go(world, home, capsys):
    converted(world, home, capsys)

    def saved():
        world.metas[OLD]["md5Checksum"] = "md5 of newer work"

    def hook():  # while the converted file is read for the last time before
        real, seen = writing.namesakes, []

        def namesakes(*a):
            seen.append(a)
            if len(seen) == 2:
                saved()
            return real(*a)

        writing.namesakes, hook.real = namesakes, real

    try:
        when_applying(capsys, hook)
    finally:
        writing.namesakes = hook.real
    assert world.metas[OLD]["md5Checksum"] == "md5 of newer work"
    assert not world.metas[OLD].get("trashed")


def test_an_office_file_saved_in_the_last_split_second_comes_back(world, home, capsys):
    converted(world, home, capsys)
    when_applying(
        capsys,
        lambda: world.before.__setitem__(
            ("update", OLD), lambda: world.metas[OLD].update(md5Checksum="md5 of newer work")
        ),
    )
    assert not world.metas[OLD].get("trashed")
    assert "applied and verified" not in outcomes(world)[0]


@pytest.mark.parametrize("when", ["while Google converts", "right before it goes"])
def test_the_only_copy_is_never_thrown_away(world, home, capsys, when):
    """The person puts the Office file into the trash themself at a bad moment."""
    converted(world, home, capsys)

    def gone():
        world.metas[OLD]["trashed"] = True
        raise http_error(404)

    def edited(meta, made):
        world.metas[OLD]["trashed"] = True
        made.tabs[0][1][""].pop()

    if when == "right before it goes":
        world.before["update", OLD] = gone
    else:
        world.edited = edited
    said = apply(capsys)[1]
    assert active(world, "Report #1")
    assert "The Office file was kept" not in said


def test_new_work_is_also_noticed_by_the_run_after_an_interruption(world, home, capsys):
    converted(world, home, capsys)
    world.before["update", OLD] = lambda: world.metas[OLD].update(md5Checksum="md5 of newer work")
    real = writing.trash

    def stops(*a):
        real(*a)
        raise KeyboardInterrupt

    writing.trash = stops
    try:
        apply(capsys)
    finally:
        writing.trash = real
    assert world.metas[OLD].get("trashed")
    said = apply(capsys)[1]
    assert not world.metas[OLD].get("trashed"), said


def with_formula():
    """Excel's own way of storing a formula with its result."""
    book, first, out = openpyxl.Workbook(), io.BytesIO(), io.BytesIO()
    book.active.title = "Log"
    for n, value in enumerate(("Start", 5, 2, 777), 1):
        book.active.cell(n, 1, value)
    book.save(first)
    with zipfile.ZipFile(first) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if name == "xl/worksheets/sheet1.xml":
                data, n = re.subn(rb'<c r="A4"([^>]*)><v>777</v></c>',
                                  rb'<c r="A4"><f>SUM(A2:A3)</f><v>7</v></c>', data)  # fmt: skip
                assert n == 1
            new.writestr(name, data)
    return out.getvalue()


def test_a_resumed_conversion_looks_at_the_results_of_formulas_again(
    world, home, capsys, monkeypatch
):
    add_office(world, "Log #1.xlsx", with_formula())
    review(world, home, capsys, GOOGLE)
    world.decide("Approve", Check="file format")
    stop_at(monkeypatch, capsys, "trash")
    made = world.content[unfinished(world)]
    (formula,) = [c for c in made.tabs["Log"].values() if c.formula]
    formula.value = lambda _: "#REF!"
    apply(capsys)
    assert not world.metas[OLD].get("trashed")
    assert "applied and verified" not in "".join(outcomes(world))


def test_the_id_of_every_converted_file_is_recorded(world, home, capsys, monkeypatch):
    converted(world, home, capsys)
    stop_at(monkeypatch, capsys, "stage", after=True)
    made = unfinished(world)
    apply(capsys)
    assert world.metas[made].get("trashed")
    assert made in run(capsys, "history")[1]


# --- formulas ----------------------------------------------------------------


def test_a_formula_below_the_row_limit_could_notice_a_change(world, home, capsys):
    count = Cell(lambda b: int(b.shows("Log", (0, 0)) == "a b"), formula='=COUNTIF(A1,"a b")')
    put(world, SimBook({"Log": {(0, 0): Cell(f"a{SPACE}b"), (5500, 1): count}}, rows=5600))
    (row,) = review(world, home, capsys, HIDDEN)
    assert "too long" in row["Please note"] and "by hand" in row["Operation"]


CLOCKS = {
    "a clock that depends on the text": ('=IF(EXACT(A1,"a b"),TODAY(),"never")', {}),
    "a clock and a table with a name": (
        '=IF(COUNTIF(Tasks,"a b"),NOW(),0)',
        {"tables": [{"tableId": "t", "name": "Tasks", "range": area(0, 1)}]}),
}  # fmt: skip


@pytest.mark.parametrize("stopped", [False, True])
@pytest.mark.parametrize("what", CLOCKS)
def test_a_clock_is_only_excused_if_it_does_not_depend_on_the_change(
    world, home, capsys, monkeypatch, what, stopped
):
    formula, more = CLOCKS[what]
    clock = Cell(lambda b: 46000 if b.shows("Log", (0, 0)) == "a b" else 0, formula=formula)
    put(world, SimBook({"Log": {(0, 0): Cell(f"a{SPACE}b"), (0, 1): clock}}, **more))
    review(world, home, capsys, HIDDEN)
    world.decide("Approve")
    if stopped:
        stop_at(monkeypatch, capsys, "edit", after=True)
    code, said = apply(capsys)
    assert code == 1 and "applied and verified" not in outcomes(world)[0], said


def test_a_clock_of_its_own_may_go_on(world, home, capsys, monkeypatch):
    ticks = iter(range(10**6))
    clock = Cell(lambda _: next(ticks), formula="=NOW()")
    put(world, SimBook({"Log": {(0, 0): Cell(f"a{SPACE}b"), (0, 1): clock}}))
    review(world, home, capsys, HIDDEN)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, "edit", after=True)
    code, said = apply(capsys)
    assert code == 0, said


def test_a_result_that_stays_changed_is_not_called_as_before(world, home, capsys):
    """The text can be put back. A formula that reads itself does not go back with it."""
    seen = []

    def gives(b):
        if b.shows("Log", (0, 0)) == "Start - end":
            seen.append(1)
        return "changed" if seen else "original"

    loop = Cell(gives, formula='=IF(A1="Start - end","changed",IF(D4=0,"original",D4))')
    put(world, SimBook({"Log": {(0, 0): Cell("Start — end"), (3, 3): loop}}))
    review(world, home, capsys)
    world.decide("Approve")
    apply(capsys)
    assert outcomes(world)[0].startswith("not verified")


def test_a_width_that_a_formula_asks_for_counts():
    cell = Cell(100, formula='=CELL("width",A1)')
    before = model(SimBook({"Log": {(0, 0): Cell("x"), (0, 1): cell}}))
    after = model(SimBook({"Log": {(0, 0): Cell("x"), (0, 1): Cell(140, formula=cell.formula)}}))
    assert after.side_effects(before, [Edit("narrow column", "100|0", 0, 0, "100 px", "140 px")])


def test_what_follows_from_a_clock_is_no_part_of_the_seal():
    def book(day):
        return model(
            SimBook(
                {
                    "Log": {
                        (0, 0): Cell(5),
                        (1, 0): Cell(day, formula="=TODAY()"),
                        (2, 0): Cell(day + 5, formula="=SUM(A1:A2)"),
                        (3, 0): Cell(6, formula="=A1+1"),
                    }
                }
            )
        )

    assert book(1).results() == book(2).results()


def test_a_long_chain_of_formulas_is_followed_quickly():
    n = 6000
    cells = {(r, 1): Cell(r, formula=f"=B{r}+LEN(A{r + 1})") for r in range(1, n)}
    cells |= {(0, 0): Cell("a — b"), (1, 0): Cell("c — d"), (0, 3): Cell(1, formula="=NOW()"),
              (1, 3): Cell(1, formula=f"=SUM(B1:B{n})")}  # fmt: skip
    held = model(SimBook({"Log": cells}, rows=n + 5))
    start = time.perf_counter()
    assert len(held._followers({("100", 0, 0)})) == 0  # B2 begins with A2
    assert len(held._followers({("100", 1, 0)})) == n  # the chain and its sum
    assert held.foretold([Edit("text", "100|1|0", 0, 0, "", "")]) is not None
    assert time.perf_counter() - start < 10


# --- rows that something needs -----------------------------------------------


def test_the_name_of_a_tab_can_have_quotation_marks(world, home, capsys):
    title = '5" x 7"'
    count = Cell(0, formula="=COUNTA('5\" x 7\"'!A5:A9)")
    sim = SimBook({title: {(0, c): Cell("x") for c in range(6)},
                   "S": {(0, c): count for c in range(6)}}, rows=10)  # fmt: skip
    (spot,) = [s for s in model(sim).spots("unused grid", "empty rows", "") if "5" in s.where[:2]]
    assert not spot.edits and "counts or names" in spot.reason


@pytest.mark.parametrize("formula, fills", [
    ("=INDEX(S!A1:A9,0,1)", True), ("=IF(TRUE,S!A1:A9)", True), ("=IFERROR(S!A1:A9)", True),
    ("=S!A1:A9", True), ("=(S!A1:A9)", True), ("=IF(A1,Tasks)", True), ("={1;2}", True),
    ("=SORT(A1:A9)", True), ("=IF(SUM(A1:A9)>0,1,2)", False), ("=SUM(A1:A9)", False),
    ("=A1&\"x: y\"", False), ("='a: b'!A1", False), ("=IF(A1=1,B1,C1)", False),
])  # fmt: skip
def test_which_formulas_can_fill_more_than_their_own_cell(formula, fills):
    assert _spills(formula, {"tasks"}) is fills


@pytest.mark.parametrize("side", ["ROWS", "COLUMNS"])
def test_rows_that_another_program_marked_stay(side):
    sim = SimBook({"Log": {(0, 0): Cell("x")}}, rows=30, columns=26)
    held = model(sim)
    data = sim.data("Log") | {"rowsRead": 30}
    mark = [{"metadataId": 7, "metadataKey": "add-on"}]
    data["rowMetadata" if side == "ROWS" else "columnMetadata"][9]["developerMetadata"] = mark
    marked = type(held)(sim.book(), {"Log": data})
    what = "empty rows" if side == "ROWS" else "empty columns"
    assert any(s.edits for s in held.spots("unused grid", what, ""))
    assert not any(s.edits for s in marked.spots("unused grid", what, ""))
    assert marked.fingerprint != held.fingerprint


def test_heights_can_be_set_after_empty_rows_are_gone(world, home, capsys):
    put(world, SimBook({"Log": {(0, c): Cell("x") for c in range(6)}}, rows=10,
                       heights={("Log", r): 50 for r in range(10)}))  # fmt: skip
    review(world, home, capsys, GRID + rule("row height", 'allowed = ["21 px"]'))
    world.decide("Approve", Check="unused grid")
    apply(capsys)
    world.decide("Approve")
    code, said = apply(capsys)
    assert code == 0, said


# --- a last look right before each attempt ------------------------------------


def test_what_the_person_types_while_a_text_is_put_back_stays(world, home, capsys, monkeypatch):
    count = Cell(lambda b: int(b.shows("Log", (0, 0)) == "Start — end"),
                 formula='=COUNTIF(A1,"Start — end")')  # fmt: skip
    put(world, SimBook({"Log": {(0, 0): Cell("Start — end"), (3, 3): count}}))
    review(world, home, capsys)
    world.decide("Approve")
    real = writing.undo_texts

    def undo(*a):
        typed = [lambda: world.edit(BOOK_ID, lambda b: setattr(
            b.tabs["Log"][0, 0], "value", "My sentence"))]  # fmt: skip
        world.fail["batch", BOOK_ID] = [committed(http_error(503))]
        monkeypatch.setattr(drive.time, "sleep", lambda _: typed.pop()() if typed else None)
        return real(*a)

    monkeypatch.setattr(writing, "undo_texts", undo)
    apply(capsys)
    assert world.content[BOOK_ID].shows("Log", (0, 0)) == "My sentence"
    assert outcomes(world)[0].startswith("not verified")


def test_a_document_that_moves_out_while_it_is_read_is_not_changed(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    folder = theirs(world)
    when_applying(capsys, lambda: world.before.__setitem__(
        ("comments", DOC_ID),
        lambda: world.metas[DOC_ID].update(ownedByMe=False, parents=[folder])))  # fmt: skip
    assert touched(world) == []


def test_the_owner_is_looked_up_before_a_second_attempt_too(world, home, capsys, monkeypatch):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    world.fail["docs batch", DOC_ID] = [ConnectionResetError("x")]
    real, tried = writing.edit, []

    def edit(*a):
        if tried:
            world.metas[DOC_ID]["ownedByMe"] = False
        tried.append(1)
        return real(*a)

    monkeypatch.setattr(writing, "edit", edit)
    apply(capsys)
    assert world.content[DOC_ID].text == "a — b\n"
    assert outcomes(world)[0].startswith("not verified")  # the first one could still arrive


def test_a_new_name_from_the_person_is_not_overwritten(world, home, capsys, monkeypatch):
    fid = "document-to-rename"
    world.add(fid, "Plan - 2026", texts("x"), "folder-Notes")
    review(world, home, capsys, NAMES)
    world.decide("Approve")
    world.fail["update", fid] = [http_error(503)]
    monkeypatch.setattr(drive.time, "sleep", lambda _: world.metas[fid].update(name="Mine"))
    apply(capsys)
    assert world.metas[fid]["name"] == "Mine"


def test_a_name_that_arrives_late_is_verified(world, home, capsys, monkeypatch):
    fid = "document-to-rename"
    world.add(fid, "Plan - 2026", texts("x"), "folder-Notes")
    review(world, home, capsys, NAMES)
    world.decide("Approve")
    world.fail["update", fid] = [http_error(503)]
    real, looks = writing.details, []

    def details(d, i):
        found = real(d, i)
        looks.append(i)
        if world.fail.get(("update", fid)) == [] and i == fid:  # after the look for "done"
            world.metas[fid]["name"] = "Plan: 2026"
        return found

    monkeypatch.setattr(writing, "details", details)
    apply(capsys)
    monkeypatch.setattr(writing, "details", real)
    assert world.metas[fid]["name"] == "Plan: 2026"
    assert "applied and verified" in run(capsys, "history")[1]


def test_an_answer_that_was_lost_each_time_is_not_a_failure(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    world.fail["docs batch", DOC_ID] = [ConnectionResetError("x")] * 3
    said = apply(capsys)[1]
    assert outcomes(world)[0].startswith("not verified: Google's answer was lost"), said


@pytest.mark.parametrize("what", ["rename", "move"])
def test_what_was_sent_and_then_changed_by_someone_is_not_out_of_date(
    world, home, capsys, monkeypatch, what
):
    fid = "document-to-change"
    world.folder("Third")
    world.add(fid, "Plan - 2026" if what == "rename" else "Invoice 7", texts("x"), "folder-Notes")
    review(world, home, capsys, NAMES if what == "rename" else PLACE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, what, after=True)
    world.metas[fid].update({"name": "Mine"} if what == "rename" else
                            {"parents": ["folder-Third"]})  # fmt: skip
    apply(capsys)
    assert any(o.startswith("not verified") for o in outcomes(world))


# --- single places ------------------------------------------------------------


def test_the_two_marks_of_one_quotation_stay_together():
    text = "“see www.x.com” and “b” end"
    places = instances("quotes", "curly", "straight", text)
    assert [len(p.changes) for p in places] == [
        0,
        0,
        2,
    ]  # a mark in an address, so its pair is for you
    assert [text[c.start] for c in places[2].changes] == ["“", "”"]
    assert places[2].start == text.index("“b”")


@pytest.mark.parametrize("line", ["\u200b", " \u200b ", "\u200b\u200b"])
def test_a_line_of_nothing_but_hidden_characters_can_be_cleaned(world, home, capsys, line):
    put(world, texts("Start", line, "End"))
    review(world, home, capsys, HIDDEN)
    world.decide("Approve")
    code, said = apply(capsys)
    assert code == 0, said


@pytest.mark.parametrize("text, at, runs, left", [
    ("abc\u200b", 3, [0, 3], [0]), ("ab\u200bcd", 2, [0, 2, 3], [0, 2]),
])  # fmt: skip
def test_no_piece_of_a_cell_is_left_without_text(text, at, runs, left):
    looks = [{"format": {"bold": bool(n)}} | ({"startIndex": n} if n else {}) for n in runs]
    cell = {"userEnteredValue": {"stringValue": text}, "textFormatRuns": looks}
    new = _rewritten(cell, [Change(at, at + 1, "")])
    assert [r.get("startIndex", 0) for r in new["textFormatRuns"]] == left, json.dumps(new)
