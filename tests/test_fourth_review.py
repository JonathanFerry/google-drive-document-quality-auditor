"""Defects that two independent reviewers found in the way from review to apply. Each case is
what went wrong, on the version they saw."""

from __future__ import annotations

import http.client
import io
import re
import socket
import threading
import zipfile

import docx
import openpyxl
import pytest
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Pt, RGBColor
from openpyxl.styles import Font, PatternFill
from openpyxl.styles.colors import Color

from drivenorm.drive import new_http
from drivenorm.normalize import google as writing
from drivenorm.normalize import ledger, office, plan
from tests import support, test_files, workspace
from tests.support import DOCX, SHEET, committed, http_error, run
from tests.test_files import (
    GOOGLE,
    OLD,
    PLACE,
    add_office,
    approve_all,
    book,
    convert_row,
    excel,
    kept,
    powerpoint,
    review,
    word,
)
from tests.test_normalize import BODY, LOST, apply, code_of, outcomes
from tests.workspace import XLSX, Cell, Para, SimBook, SimDoc, Table, look

home, world = test_files.home, test_files.world
DOC_ID, BOOK_ID = "document-with-faults", "spreadsheet-with-faults"
HAND = "for you to do by hand"


def rule(feature, what):
    return f'\n[[rule]]\nfeature = "{feature}"\n{what}\n'


def texts(*lines):
    return SimDoc(*(Para.of((t, BODY)) for t in lines))


def put(google, content, name="Plan"):
    kind = {"mime": SHEET} if isinstance(content, SimBook) else {}
    google.add(BOOK_ID if kind else DOC_ID, name, content, "folder-Notes", **kind)


def write_below(google, text="Something new"):
    google.edit(DOC_ID, lambda d: d.tabs[0][1][""].append(Para.of((text, BODY))))


def again(capsys):
    return run(capsys, "review", "--all", "--rules-only")


def stop_at(monkeypatch, capsys, step, after=False):
    """Apply, and stop the program at this request."""
    real = getattr(writing, step)

    def stopped(*args):
        if after:
            real(*args)
        raise KeyboardInterrupt

    code = code_of(run(capsys, "preview")[1])
    monkeypatch.setattr(writing, step, stopped)
    assert run(capsys, "apply", "--confirm", code)[0] == 130
    monkeypatch.setattr(writing, step, real)


def reports(google):
    return sorted(n for n in google.active if "Report" in n)


def report_text(google):
    return google.content[google.active["Report #1"]["id"]].text


# --- renewing ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["Plan", "Trip: Plan"])
@pytest.mark.parametrize("where", ["scan", "planning"])
def test_renewing_never_drops_a_change_of_a_file_it_could_not_read(
    world, home, capsys, monkeypatch, name, where
):
    put(world, texts("a — b"), name)
    review(world, home, capsys)
    world.decide("Approve")
    write_below(world)
    apply(capsys)
    if where == "scan":
        world.fail["doc", DOC_ID] = [http_error(403)] * 3
        code, said = run(capsys, "review", "--renew")
    else:
        with monkeypatch.context() as m:
            m.setattr(plan, "load", lambda *_: (_ for _ in ()).throw(http_error(403)))
            code, said = run(capsys, "review", "--renew")
    assert code == 1 and "not proposed" in said
    world.fail.clear()
    code, said = apply(capsys)
    assert code == 1 and "The Sheet stays" in said and outcomes(world)[0].startswith("out of date")


def test_renewing_after_the_file_was_deleted_settles_it(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    world.metas[DOC_ID]["trashed"] = True
    apply(capsys)
    assert run(capsys, "review", "--renew")[0] == 0
    assert "Everything is done" in apply(capsys)[1]


def test_renewing_asks_only_what_the_review_asked(world, home, capsys):
    put(world, SimDoc(Para.of(("a — b", look("Georgia", 31)))))
    assert len(review(world, home, capsys)) == 1
    world.decide("Approve")
    write_below(world)
    apply(capsys)
    run(capsys, "review", "--renew")
    assert {r["Judged by"] for r in world.rows()} == {"your rule"}


def test_a_rejection_just_before_renewing_is_remembered(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    write_below(world)
    apply(capsys)
    world.decide("Reject")
    run(capsys, "review", "--renew")
    assert len(world.rows()) == 1 and "Plan" in run(capsys, "rejections")[1]
    assert apply(capsys)[0] == 0


# --- rejections -------------------------------------------------------------


def test_a_rejection_does_not_hide_another_placeholder_or_error(world, home, capsys):
    put(world, texts("Budget: [TBD]"))
    put(world, SimBook({"Log": {(0, 0): Cell("#REF!", formula="=X"), (1, 0): Cell("t")}}))
    rules = rule("placeholder", 'forbidden = ["[TBD]"]') + rule(
        "error cell", 'forbidden = ["#REF!"]')  # fmt: skip
    assert len(review(world, home, capsys, rules)) == 2
    world.decide("Reject")
    assert apply(capsys)[0] == 0
    assert "nothing to propose" in again(capsys)[1]
    write_below(world)  # nothing that was rejected changes by this
    assert "nothing to propose" in again(capsys)[1]
    write_below(world, "A contract sum: [TBD]")
    world.edit(BOOK_ID, lambda b: b.tabs["Log"].update({(5, 3): Cell("#REF!", formula="=Y")}))
    again(capsys)
    assert {r["Check"] for r in world.rows()} == {"placeholder", "error cell"}


def test_a_rejection_does_not_move_to_a_paragraph_of_the_same_text(world, home, capsys):
    put(world, texts("Same — line", "between", "Same — line"))
    review(world, home, capsys)
    world.decide("Reject", Where="paragraph 1")
    apply(capsys)
    run(capsys, "review", "--give-up")
    world.edit(DOC_ID, lambda d: d.tabs[0][1][""].pop(0))
    assert again(capsys)[0] == 0 and len(world.rows()) == 1


def test_a_rejection_in_the_open_review_is_taken_back_there(world, home, capsys):
    put(world, texts("a — b", "c — d"))
    review(world, home, capsys)
    world.decide("Reject", Where="paragraph 1")
    apply(capsys)
    known = run(capsys, "rejections")[1].split()[0]
    code, said = run(capsys, "rejections", "--allow", known)
    assert code == 2 and "in the Sheet instead" in said


# --- done by hand -----------------------------------------------------------


@pytest.mark.parametrize("fixed", [True, False])
def test_done_by_hand_is_about_one_place(world, home, capsys, fixed):
    put(world, texts("alpha —", "beta —"))
    review(world, home, capsys)
    world.decide("Reject", Where="paragraph 1")
    world.decide("Done manually", Where="paragraph 2")
    new = "beta" if fixed else "beta, but still —"
    world.edit(DOC_ID, lambda d: d.tabs[0][1][""].__setitem__(1, Para.of((new, BODY))))
    code, said = apply(capsys)
    assert (code, "still in the file" in said) == ((0, False) if fixed else (1, True)), said


def test_done_by_hand_is_checked_in_the_converted_file(world, home, capsys, monkeypatch):
    monkeypatch.setattr(test_files, "RULES", test_files.RULES + rule(
        "placeholder", 'forbidden = ["[TBD]"]'))  # fmt: skip
    add_office(world, data=word("Sum: [TBD]"))
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    world.decide("Done manually", Operation=HAND)
    code, said = apply(capsys)
    assert code == 1 and "still in the file" in said and world.metas[OLD]["trashed"]


def test_a_file_that_cannot_be_checked_does_not_stop_the_others(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Done manually")
    world.metas[DOC_ID]["ownedByMe"] = False
    world.fail["doc", DOC_ID] = [http_error(403)]
    code, _ = apply(capsys)
    assert code == 1 and "could not be checked" in outcomes(world)[0]


# --- what the person is shown -----------------------------------------------


def test_each_place_has_a_name_of_its_own(world, home, capsys):
    cells = [[[Para.of(("Yes — ok", BODY))] for _ in "ab"] for _ in "12"]
    odd = [Para.of((f"odd {n}", look("Arial", 12))) for n in range(9)]
    put(world, SimDoc(Table(cells), *odd, Para.of(("x", BODY)), odd[0]))
    rows = review(world, home, capsys)
    assert {r["Where"] for r in rows if r["Check"] == "dash"} == {
        f"table 1, row {r}, column {c}, paragraph 1" for r in (1, 2) for c in (1, 2)}  # fmt: skip
    fonts = [r for r in rows if r["Check"] == "font"]
    assert [(r["Where"], r["Places"]) for r in fonts] == [
        ("paragraph 1 to 9 (“odd 0”)", 9), ("paragraph 11 (“odd 0”)", 1)]  # fmt: skip


def test_what_cannot_be_seen_is_said(world, home, capsys):
    chip = {"dateElement": {"dateId": "d"}}
    put(world, SimDoc(Para.of(("pay \u202e001 — 5\u202c now", BODY)),
                      Para.of(("Due ", BODY), (chip, {}), (" — firm", BODY)),
                      Para.of(("co\u2011op", BODY))))  # fmt: skip
    rows = {r["Where"]: r for r in review(world, home, capsys)}
    assert "\\u202e001" in rows["paragraph 1"]["Now"] and "\u202e" not in str(rows)
    assert rows["paragraph 2"]["Now"] == "Due […] — firm"
    assert rows["paragraph 2"]["Proposed"] == "Due […] - firm"
    assert rows["paragraph 3"]["Change"] == "dash: non-breaking hyphen → hyphen"


def test_a_change_in_a_long_text_is_shown_with_what_is_around_it(world, home, capsys):
    put(world, texts("\u202fx" * 300))
    rows = review(world, home, capsys, rule("hidden character", "allowed = []"))
    assert len(rows) == 300 and len({r["Where"] for r in rows}) == 300
    assert all(len(r["Proposed fix"]) < 5000 and r["Now"] != r["Proposed"] for r in rows)


def test_a_conversion_is_not_approved_with_the_rest_of_its_file(world, home, capsys):
    add_office(world, data=word("One — more"))
    review(world, home, capsys, GOOGLE)
    world.decide("Approve remaining", "FILES")
    said = run(capsys, "preview")[1]
    assert "wait for a conversion" in said and "for you to decide in FINDINGS" in said


def test_two_files_with_one_name_are_told_apart(world, home, capsys):
    for n, folder in enumerate(("folder-Notes", "folder-Notes", "folder-Invoices")):
        world.add(f"document-of-a-pair-{n}", "Plan" if n else "Other", texts("a — b"), folder)
    review(world, home, capsys)
    assert {r["File"] for r in world.rows("FILES")} == {
        "Other", "Plan (in Notes)", "Plan (in Invoices)"}  # fmt: skip


def test_a_look_in_an_office_file_is_changed_everywhere_and_says_so(world, home, capsys):
    def odd(d):
        for n in range(3):
            r = d.add_paragraph().add_run(f"odd {n}")
            r.font.name, r.font.size = "Arial", Pt(12)

    add_office(world, data=word(more=odd))
    (row,) = [r for r in review(world, home, capsys, GOOGLE) if r["Check"] == "font"]
    assert row["Where"] == "everywhere in the file" and int(row["Places"]) >= 3


# --- spreadsheets -----------------------------------------------------------


def test_a_formula_that_changes_only_a_sign_or_a_dash_is_noticed(world, home, capsys):
    sign = Cell(lambda b: -1 if b.shows("Log", (0, 0)) == "3 - 5" else 1, formula="=IF(A1,-1,1)")
    put(world, SimBook({"Log": {(0, 0): Cell("3 – 5"), (2, 2): sign}}))
    review(world, home, capsys)
    world.decide("Approve", Operation="replace text")
    code, said = apply(capsys)
    assert code == 1 and "the result of a formula changed (Log!C3)" in said
    assert world.content[BOOK_ID].shows("Log", (0, 0)) == "3 – 5"


def test_the_source_of_a_list_of_choices_is_left_to_the_person(world, home, capsys):
    for area in ("=Log!$A$1:$A$2", "=A:A", "=Weekdays"):
        choice = {"dataValidation": {"condition": {
            "type": "ONE_OF_RANGE", "values": [{"userEnteredValue": area}]}}}  # fmt: skip
        put(world, SimBook({"Log": {(0, 0): Cell("Mon – Fri"), (1, 0): Cell("Sat"),
                                    (0, 3): Cell("Sat", more=choice)}}))  # fmt: skip
        world._touch(BOOK_ID)
        (row,) = [r for r in review(world, home, capsys) if r["Check"] == "dash"]
        assert "list of choices" in row["Please note"], area
        run(capsys, "review", "--give-up")


def test_a_cell_that_becomes_empty_and_one_that_would_become_a_formula(world, home, capsys):
    put(world, SimBook({"Log": {(0, 0): Cell("\u200b"), (1, 0): Cell("\u200b=SUM(A1)")}}))
    rows = review(world, home, capsys, rule("hidden character", "allowed = []"))
    (formula,) = [r for r in rows if r["Operation"] == HAND]
    assert "taken for a formula" in formula["Please note"]
    world.decide("Approve")
    world.decide("Reject", Operation=HAND)
    code, said = apply(capsys)
    assert code == 0, said


def test_what_someone_types_into_the_cell_itself_is_kept(world, home, capsys):
    put(world, book())
    review(world, home, capsys)
    world.decide("Approve", Operation="replace text")
    world.before["cells", BOOK_ID] = lambda: world.edit(
        BOOK_ID, lambda b: setattr(b.tabs["Log"][1, 0], "value", "My sentence"))  # fmt: skip
    code, said = apply(capsys)
    assert code == 1 and world.content[BOOK_ID].shows("Log", (1, 0)) == "My sentence", said


def test_taking_a_text_back_does_not_overwrite_what_someone_typed(world, home, capsys, monkeypatch):
    count = Cell(lambda b: int(b.shows("Log", (0, 0)) == "Start — end"), formula="=COUNTIF(A1)")
    put(world, book(cells={(3, 3): count}))
    review(world, home, capsys)
    world.decide("Approve", Operation="replace text")
    real = writing.edit

    def edit(*args):
        real(*args)
        world.edit(BOOK_ID, lambda b: setattr(b.tabs["Log"][0, 0], "value", "My sentence"))

    monkeypatch.setattr(writing, "edit", edit)
    code, said = apply(capsys)
    assert code == 1 and "not exactly as expected" in said
    assert world.content[BOOK_ID].shows("Log", (0, 0)) == "My sentence"


# --- the review Sheet -------------------------------------------------------


def test_a_review_whose_sheet_cannot_be_written_can_be_given_up(world, home, capsys):
    put(world, texts("a — b"))
    (home / "rules.toml").write_text(test_files.RULES.format(""), "utf-8")
    run(capsys, "learn")
    world.fail["values", "*"] = [http_error(400)] * 9
    assert again(capsys)[0] != 0
    world.fail.clear()
    assert run(capsys, "review", "--give-up")[0] == 0
    assert all(m.get("trashed") for m in world.made)
    assert again(capsys)[0] == 0


def test_a_finished_sheet_is_not_made_twice(world, home, capsys, monkeypatch):
    put(world, texts("a — b"))
    (home / "rules.toml").write_text(test_files.RULES.format(""), "utf-8")
    run(capsys, "learn")
    real = ledger.Ledger.update

    def stop(self, current, **values):
        if values.get("state") == "open":
            raise KeyboardInterrupt
        return real(self, current, **values)

    monkeypatch.setattr(ledger.Ledger, "update", stop)
    assert again(capsys)[0] == 130
    monkeypatch.setattr(ledger.Ledger, "update", real)
    world.decide("Approve")
    assert again(capsys)[0] == 0
    assert len(world.made) == 1 and world.rows()[0]["Decision"] == "Approve"


# --- a conversion that is resumed -------------------------------------------


@pytest.mark.parametrize("trouble", ["stopped", "server"])
def test_what_is_approved_after_an_interruption_is_really_done(
    world, home, capsys, monkeypatch, trouble
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve", Check="file format")
    world.decide("Manual review", Check="dash")
    if trouble == "stopped":
        stop_at(monkeypatch, capsys, "trash")
    else:
        world.fail["update", OLD] = [http_error(503)] * 5
        assert apply(capsys)[0] != 0
    world.decide("Approve", Check="dash")
    code, said = apply(capsys)
    assert code == 0, said
    assert "Start - end" in report_text(world) and reports(world) == ["Report #1"]


def test_what_is_approved_when_the_old_file_is_gone_is_not_claimed(
    world, home, capsys, monkeypatch
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve", Check="file format")
    world.decide("Manual review", Check="dash")
    stop_at(monkeypatch, capsys, "trash", after=True)
    world.decide("Approve", Check="dash")
    code, said = apply(capsys)
    assert code == 1 and "a Google file already" in said and "Start — end" in report_text(world)
    run(capsys, "review", "--renew")
    world.decide("Approve")
    code, said = apply(capsys)
    assert code == 0 and "Start - end" in report_text(world), said


@pytest.mark.parametrize("who", ["person", "tool"])
def test_a_file_that_moved_during_the_interruption_stays_there(
    world, home, capsys, monkeypatch, who
):
    place = '\n[[place]]\nname = "Report*"\nfolder = "Invoices"\n' if who == "tool" else ""
    monkeypatch.setattr(test_files, "RULES", test_files.RULES + place)
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    world.decide("Manual review", Check="location")
    stop_at(monkeypatch, capsys, "trash")
    world.decide("Approve", Check="location")
    if who == "person":
        world.metas[OLD]["parents"] = ["folder-Invoices"]
    code, said = apply(capsys)
    if who == "person":  # another folder can have other rules, as without an interruption
        assert code == 1 and "out of date" in said
        assert not world.metas[OLD].get("trashed") and reports(world) == ["Report #1.docx"]
        return
    assert code == 0, said
    assert world.active["Report #1"]["parents"] == ["folder-Invoices"]
    assert reports(world) == ["Report #1"]


def test_a_copy_that_google_was_late_to_list_is_removed(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    world.fail["create", ""] = [committed(LOST)]
    real, late = writing.staged, iter([[]] * 4)
    monkeypatch.setattr(writing, "staged", lambda *a: next(late, None) or real(*a))
    code, said = apply(capsys)
    assert code == 0 and reports(world) == ["Report #1"], said


@pytest.mark.parametrize("step", ["raw", "trash"])
def test_a_file_that_was_locked_meanwhile_is_kept_alone(world, home, capsys, monkeypatch, step):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, step)
    world.metas[OLD]["contentRestrictions"] = [{"readOnly": True}]
    code, said = apply(capsys)
    assert code == 1 and "locked" in said and kept(world)


def test_an_unfinished_file_that_someone_works_in_is_kept(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, "edit")
    (fid,) = [i for i, m in world.metas.items() if m["name"].startswith("CONVERTING")]
    world.edit(fid, lambda d: d.tabs[0][1][""].append(Para.of("My new work")))
    code, said = apply(capsys)
    assert code == 1 and "someone changed the converted file" in said
    assert not world.metas[fid].get("trashed") and not world.metas[OLD].get("trashed")


def test_a_stop_after_the_last_step_is_not_taken_for_a_failure(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    real = ledger.Ledger.set_conversion

    def stop(self, conversion):
        real(self, conversion)
        if conversion.state == "finished":
            raise KeyboardInterrupt

    monkeypatch.setattr(ledger.Ledger, "set_conversion", stop)
    assert apply(capsys)[0] == 130
    monkeypatch.setattr(ledger.Ledger, "set_conversion", real)
    code, said = apply(capsys)
    assert code == 0 and reports(world) == ["Report #1"], said


def test_what_was_begun_can_be_finished_after_new_rules(world, home, capsys, monkeypatch):
    put(world, texts("a — b", "c — d"))
    review(world, home, capsys)
    world.decide("Approve", Where="paragraph 1")
    stop_at(monkeypatch, capsys, "edit", after=True)
    run(capsys, "learn", "--refresh")
    world.decide("Approve")
    assert run(capsys, "review", "--give-up")[0] == 2
    code, said = apply(capsys)
    assert code == 1 and "Only what an interrupted run has begun" in said
    assert world.content[DOC_ID].text == "a - b\nc — d\n"  # and nothing new
    assert run(capsys, "review", "--give-up")[0] == 0


def test_an_odd_file_does_not_block_everything(world, home, capsys, monkeypatch):
    def without_grid(d):
        for t in d.tables:
            t._tbl.remove(t._tbl.tblGrid)

    add_office(world, data=word(more=without_grid))
    note = convert_row(review(world, home, capsys, GOOGLE))["Please note"]
    assert "cannot be compared" in note
    run(capsys, "review", "--give-up")
    add_office(world)
    world._touch(OLD)
    review(world, home, capsys, GOOGLE)
    with monkeypatch.context() as m:
        m.setattr(office, "differences", lambda *_: 1 // 0)
        code, said = approve_all(world, capsys)
    assert code == 1 and "The Office file was kept" in said and kept(world)


def test_a_move_that_is_sent_twice_is_not_a_failure(world, home, capsys):
    """Google may refuse the second one, because the file is no longer in the old folder."""
    world.add("document-to-move-it", "Invoice 7", texts("x"), "folder-Notes")
    review(world, home, capsys, PLACE)
    world.fail["update", "document-to-move-it"] = [committed(LOST)]
    real = world._update

    def update(**what):
        go = real(**what).answer

        def answer():
            try:
                return go()
            except AssertionError:
                raise http_error(400) from None

        return support.Request(answer)

    world._update = update
    code, said = approve_all(world, capsys)
    assert code == 0, said


# --- what a conversion can lose ---------------------------------------------


def test_resolved_comments_also_keep_a_file(world, home, capsys):
    add_office(world)
    world.notes[OLD] = {"old-1": "x"}
    assert "comments" in convert_row(review(world, home, capsys, GOOGLE))["Please note"]


def dressed(d):
    for n in range(2):
        r = d.add_paragraph(style="List Number").add_run(f"step {n}")
        r.font.name, r.font.size, r.bold = "Georgia", Pt(12), True
        r.font.color.rgb = RGBColor(255, 0, 0)
        d.paragraphs[-1].alignment = 1


def spoiled(what):
    def change(_, made):
        for p in made.tabs[0][1][""]:
            if getattr(p, "text", "").startswith("step"):
                if what == "lists":
                    p.bullet = None
                elif what == "numbers":
                    p.numbered = False
                elif what == "alignment":
                    p.side = None
                for c in p.chars:
                    c[1].pop({"color": "foregroundColor"}.get(what, what), None)

    return change


@pytest.mark.parametrize("what", ["nothing", "lists", "numbers", "alignment", "color", "bold"])
def test_a_document_that_lost_its_dress_is_thrown_away(world, home, capsys, what):
    add_office(world, data=word(more=dressed))
    review(world, home, capsys, GOOGLE)
    world.edited = spoiled(what)
    code, said = approve_all(world, capsys)
    if what == "nothing":
        assert code == 0, said
    else:
        assert code == 1 and "is not the same" in said and kept(world), said


def rewritten(data, part, change):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            raw = old.read(name)
            if name == part:
                assert change(raw) != raw
                raw = change(raw)
            new.writestr(name, raw)
    return out.getvalue()


def calculated():
    """A workbook with a formula whose result was saved, as Excel does it."""

    def look_(b):
        b.active["A2"].number_format = "0.00"
        b.active["A5"].font = b.active["A5"].font + docx_bold
        b.active["A5"].alignment = side

    from openpyxl.styles import Alignment, Font

    docx_bold, side = Font(b=True, name="Georgia", sz=10), Alignment(horizontal="center")
    return rewritten(
        excel(look_), "xl/worksheets/sheet1.xml",
        lambda raw: re.sub(rb'(<c r="A3"[^>]*>)<v>', rb"\1<f>A2/2</f><v>", raw))  # fmt: skip


@pytest.mark.parametrize("what", ["nothing", "formula", "fill", "color", "format", "bold", "side"])
def test_a_spreadsheet_that_lost_its_dress_is_thrown_away(world, home, capsys, what):
    add_office(world, "Log #1.xlsx", calculated())
    review(world, home, capsys, GOOGLE)

    def change(_, made):
        cells = made.tabs["Log"]
        kept_ = {"bold": ("textFormat", "side"), "side": ("horizontalAlignment", "bold")}
        if what == "formula":
            cells[2, 0].formula = "=2.5"
        elif what == "fill":
            cells[1, 0].bg = "#ff0000"
        elif what == "color":
            cells[1, 0].fg = "#ff0000"
        elif what == "format":
            cells[1, 0].more = {}
        elif what in kept_:
            cells[4, 0].more["userEnteredFormat"].pop(kept_[what][0])

    world.edited = change
    code, said = approve_all(world, capsys)
    if what == "nothing":
        assert code == 0, said
    else:
        assert code == 1 and "is not the same" in said and kept(world), said


def xml(text):
    space = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    return docx.oxml.parse_xml(text.replace(">", f" {space}>", 1))


def field(d):
    d.add_paragraph()._p.append(xml('<w:fldSimple w:instr="PAGE"><w:r/></w:fldSimple>'))


def hidden(d):
    d.add_paragraph().add_run("secret").font.hidden = True


def landscape(d):
    d.sections[0].orientation = 1


def inner_link(d):
    d.add_paragraph()._p.append(xml('<w:hyperlink w:anchor="here"><w:r/></w:hyperlink>'))


def merged(d):
    d.tables[0].cell(0, 0).merge(d.tables[0].cell(0, 1))


@pytest.mark.parametrize("more, why", [
    (field, "fields"), (hidden, "hidden text"), (lambda d: d.add_section(), "several sections"),
    (landscape, "landscape"), (inner_link, "links to a place"), (merged, "merged table cells"),
])  # fmt: skip
def test_what_google_may_drop_from_a_document_keeps_it(more, why):
    data = word(more=more)
    facts = office.read({"id": "x", "name": "a.docx", "mimeType": DOCX}, data, 100)
    assert any(why in r for r in office.risks(facts, data))


@pytest.mark.parametrize("more, why", [
    (lambda b: b.active.row_dimensions.__getitem__(2).__setattr__("hidden", True), "hidden rows"),
    (lambda b: b.create_sheet("More").__setattr__("sheet_state", "hidden"), "hidden tabs"),
    (lambda b: b.active["A5"].__setattr__("hyperlink", "https://example.test"), "links in cells"),
])  # fmt: skip
def test_what_google_may_drop_from_a_workbook_keeps_it(more, why):
    data = excel(more)
    facts = office.read({"id": "x", "name": "a.xlsx", "mimeType": XLSX}, data, 100)
    assert any(why in r for r in office.risks(facts, data))


def test_what_excel_writes_into_every_file_is_no_risk():
    extra = (b'<extLst><ext uri="{EB79DEF2-80B8-43e5-95BD-54CBDDF9020C}"><slicerStyles/></ext>'
             b"</extLst></styleSheet>")  # fmt: skip
    data = rewritten(excel(), "xl/styles.xml", lambda raw: raw.replace(b"</styleSheet>", extra))
    facts = office.read({"id": "x", "name": "a.xlsx", "mimeType": XLSX}, data, 100)
    assert office.risks(facts, data) == []


def test_frozen_rows_are_compared(world, home, capsys):
    add_office(world, "Log #1.xlsx", excel(lambda b: setattr(b.active, "freeze_panes", "A2")))
    review(world, home, capsys, GOOGLE)
    code, said = approve_all(world, capsys)  # the stand-in forgets them
    assert code == 1 and "frozen" in said and kept(world)


# --- requests ---------------------------------------------------------------


@pytest.mark.parametrize("once, times", [(False, 2), (True, 1)])
def test_a_request_that_makes_a_file_is_never_sent_twice(once, times):
    """A real server that takes the request and hangs up. The library sends it again."""
    seen = []
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5)

        def serve():
            try:
                while True:
                    connection, _ = server.accept()
                    with connection:
                        connection.settimeout(5)
                        got = b""
                        while not got.endswith(b"\r\n\r\nx"):
                            got += connection.recv(4096)
                        seen.append(got)
            except OSError:
                return  # closed: the test is over

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        client = new_http(once)
        with pytest.raises((OSError, http.client.HTTPException)):
            client.request(f"http://127.0.0.1:{server.getsockname()[1]}/", "POST", "x")
        client.close()
        thread.join(0.3)
    assert len(seen) == times


# --- files that go away in between ------------------------------------------


@pytest.mark.parametrize("step", ["raw", "trash"])
def test_when_the_office_file_went_away_nothing_else_is_thrown_away(
    world, home, capsys, monkeypatch, step
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, step)
    world.metas[OLD]["trashed"] = True
    code, said = apply(capsys)
    if step == "trash":  # it was complete and checked already
        assert code == 0 and reports(world) == ["Report #1"], said
    else:
        (left,) = [n for n in world.active if n.startswith("CONVERTING")]
        assert code == 1 and "not checked" in said and left in said


def test_when_the_converted_file_was_thrown_away_the_office_file_stays(
    world, home, capsys, monkeypatch
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, "trash")
    (fid,) = [i for i, m in world.metas.items() if m["name"].startswith("CONVERTING")]
    world.metas[fid]["trashed"] = True
    code, said = apply(capsys)
    assert code == 1 and "The Office file was kept" in said and kept(world)


def test_a_file_that_someone_moved_already_is_not_moved(world, home, capsys):
    world.add("document-to-move-it", "Invoice 7", texts("x"), "folder-Notes")
    review(world, home, capsys, PLACE)
    world.metas["document-to-move-it"]["parents"] = ["folder-Invoices"]
    code, _ = approve_all(world, capsys)
    assert code == 1 and "in another folder since this was proposed" in outcomes(world)[0]


# --- what a third look at the repairs found ----------------------------------


def text_at(google, fid):
    return google.content[fid].text


def unfinished(google):
    (fid,) = [i for i, m in google.metas.items() if m["name"].startswith("CONVERTING")]
    return fid


def type_in(google, fid):
    google.edit(fid, lambda d: d.tabs[0][1][""].append(Para.of("My new work")))


@pytest.mark.parametrize("step, after", [("raw", False), ("stage", True)])
def test_work_in_a_file_that_was_never_read_is_kept_too(
    world, home, capsys, monkeypatch, step, after
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, step, after)
    fid = unfinished(world)
    type_in(world, fid)
    code, said = apply(capsys)
    assert code == 1 and "someone changed the converted file" in said
    assert not world.metas[fid].get("trashed") and not world.metas[OLD].get("trashed")


def test_an_unfinished_file_that_cannot_be_read_is_kept(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, "raw")
    fid = unfinished(world)
    world.fail["doc", fid] = [http_error(400)] * 3
    code, said = apply(capsys)
    assert code == 1 and "could not be compared" in said
    assert not world.metas[fid].get("trashed") and not world.metas[OLD].get("trashed")


def test_work_during_the_run_itself_is_kept(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    real = writing.edit

    def edit(writer, meta, *args):
        type_in(world, meta["id"])
        return real(writer, meta, *args)

    monkeypatch.setattr(writing, "edit", edit)
    code, said = apply(capsys)
    assert code == 1 and "someone changed the converted file" in said
    assert "My new work" in text_at(world, unfinished(world))
    assert not world.metas[OLD].get("trashed")


def test_a_second_copy_that_someone_works_in_is_kept(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    world.fail["create", ""] = [committed(LOST)]
    real, late = writing.staged, iter([[]] * 4)

    def staged(*args):
        found = next(late, None)
        if found is None:
            found = real(*args)
            for meta in found:
                if len(found) == 2 and "My new work" not in text_at(world, meta["id"]):
                    type_in(world, meta["id"])
        return found

    monkeypatch.setattr(writing, "staged", staged)
    code, said = apply(capsys)
    assert code == 1 and "someone changed the converted file" in said
    assert not any(m.get("trashed") for m in world.metas.values() if "Report" in m["name"])


def test_a_converted_file_that_the_person_keeps_is_checked_again(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, "edit")
    fid = unfinished(world)
    type_in(world, fid)
    apply(capsys)
    before = run(capsys, "check", "--all")[1]
    world.metas[OLD]["trashed"] = True
    world.metas[fid]["name"] = "Report #1"  # as the message says
    after = run(capsys, "check", "--all")[1]
    assert re.search(r"(\d+) files checked", before)[1] == re.search(
        r"(\d+) files checked", after)[1]  # fmt: skip
    run(capsys, "review", "--renew")
    apply(capsys)
    assert not world.metas[fid].get("trashed")


@pytest.mark.parametrize("fixed", [True, False])
def test_done_by_hand_is_also_checked_after_renewing(world, home, capsys, fixed):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    write_below(world)
    apply(capsys)
    run(capsys, "review", "--renew")
    world.decide("Done manually")
    if fixed:
        world.edit(DOC_ID, lambda d: d.tabs[0][1][""].__setitem__(0, Para.of(("a - b", BODY))))
    assert apply(capsys)[0] == (0 if fixed else 1)


def test_full_storage_stops_only_the_conversion(world, home, capsys):
    add_office(world)
    world.add("document-that-comes-last", "Zed", texts("a — b"), "folder-Notes")
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    world.fail["create", ""] = [http_error(403, "storageQuotaExceeded")] * 9
    code, said = apply(capsys)
    assert code == 1 and "storage of this Google account is full" in said
    assert not world.metas[OLD].get("trashed") and reports(world) == ["Report #1.docx"]
    assert text_at(world, "document-that-comes-last") == "a - b\n"
    assert run(capsys, "review", "--give-up")[0] == 0


def test_a_daily_limit_leaves_nothing_marked_as_sent(world, home, capsys):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approve")
    world.fail["create", ""] = [http_error(403, "dailyLimitExceeded")] * 9
    assert apply(capsys)[0] == 2 and kept(world)
    assert run(capsys, "review", "--give-up")[0] == 0


def test_a_dollar_in_the_name_of_a_tab_is_part_of_it(world, home, capsys):
    area = [{"userEnteredValue": "='Costs $'!$A$1:$A$2"}]
    choice = {"dataValidation": {"condition": {"type": "ONE_OF_RANGE", "values": area}}}
    put(world, SimBook({"Log": {(0, 0): Cell("Mon – Fri"), (0, 3): Cell("Sat", more=choice)},
                        "Costs $": {(0, 0): Cell("Sat – Sun")}}))  # fmt: skip
    rows = {r["Now"]: r for r in review(world, home, capsys) if r["Check"] == "dash"}
    assert rows["Mon – Fri"]["Operation"] == "replace text"
    assert "list of choices" in rows["Sat – Sun"]["Please note"]


# --- the same, or not the same ----------------------------------------------


def red(d):
    for n in range(2):
        r = d.add_paragraph().add_run(f"red {n}")
        r.font.name, r.font.size = "Georgia", Pt(12)
        r.font.color.rgb = RGBColor(255, 0, 0)


@pytest.mark.parametrize("other", [{"fg": "#0000ff"}, {"font": "Arial"}, {"size": 9}, {}])
def test_the_look_of_each_paragraph_counts_not_only_that_it_occurs(world, home, capsys, other):
    add_office(world, data=word(more=red))
    review(world, home, capsys, GOOGLE)

    def change(_, made):
        for p in made.tabs[0][1][""]:
            if getattr(p, "text", "").startswith("red 1"):
                for c in p.chars:
                    c[1].update(look(**other))

    world.edited = change
    code, said = approve_all(world, capsys)
    assert code == bool(other) and kept(world) == bool(other), said


@pytest.mark.parametrize("color, same", [("#365f91", True), ("#123456", True), (None, False)])
def test_a_heading_in_a_color_of_the_theme_can_be_converted(world, home, capsys, color, same):
    add_office(world)  # its heading has the color that Word gives every heading
    review(world, home, capsys, GOOGLE)

    def change(_, made):
        for p in made.tabs[0][1][""]:
            if getattr(p, "kind", "").startswith("HEADING"):
                for c in p.chars:
                    c[1].pop("foregroundColor", None)
                    c[1].update(look(fg=color) if color else {})

    world.edited = change
    code, said = approve_all(world, capsys)
    assert (code == 0) == same, said


def test_a_line_break_inside_a_paragraph_does_not_hide_the_place(world, home, capsys):
    def broken(d):
        r = d.add_paragraph().add_run("Street 1 — left\nTown")
        r.font.name, r.font.size = "Georgia", Pt(12)

    add_office(world, data=word(more=broken))
    review(world, home, capsys, GOOGLE)
    code, said = approve_all(world, capsys)
    assert code == 0 and "Street 1 - left\vTown" in report_text(world), said


@pytest.mark.parametrize("lost", [True, False])
def test_a_link_on_a_slide_must_arrive(world, home, capsys, lost):
    def linked(slide):
        run_ = slide.shapes[0].text_frame.paragraphs[0].runs[0]
        run_.hyperlink.address = "https://example.test/x"

    add_office(world, "Talk #1.pptx", powerpoint(linked))
    review(world, home, capsys, GOOGLE)

    def change(_, made):
        for c in made.slides[0][0][0].chars if lost else []:
            c[1].pop("link", None)

    world.edited = change
    code, said = approve_all(world, capsys)
    assert code == lost and ("the links" in said) == lost, said


@pytest.mark.parametrize("lost", [True, False])
def test_the_color_of_an_empty_cell_must_arrive(world, home, capsys, lost):
    def colored(b):
        b.active["C3"].fill = PatternFill("solid", fgColor="FFFF0000")

    add_office(world, "Log #1.xlsx", excel(colored))
    review(world, home, capsys, GOOGLE)
    world.edited = lambda _, made: made.tabs["Log"].pop((2, 2)) if lost else None
    code, said = approve_all(world, capsys)
    assert code == lost and ("cell color" in said) == lost, said


def compared(google, **old):
    """What is said about one cell with this look in Excel and that look in Google."""
    b = openpyxl.Workbook()
    cell = b.active["A1"]
    cell.value = 5
    for name, value in old.items():
        setattr(cell, name, value)
    plain = {"backgroundColorStyle": workspace.color("#ffffff"),
             "textFormat": {"foregroundColorStyle": workspace.color("#000000")}}  # fmt: skip
    return list(office._cell_looks(cell, {
        "formattedValue": "5", "userEnteredFormat": google,
        "effectiveFormat": plain | google}))  # fmt: skip


def ink(value):
    return {"textFormat": {"foregroundColorStyle": workspace.color(value)}}


def paper(value):
    return {"backgroundColorStyle": workspace.color(value)}


@pytest.mark.parametrize("old, new, same", [
    (Color(theme=1), "#000000", True), (Color(theme=1, tint=0.35), "#595959", True),
    (Color(theme=5), "#ed7d31", True), (Color(theme=5), "#000000", False),
    (Color(theme=0), "#ffffff", True), (Color(theme=0), "#000000", False),
    (Color(indexed=10), "#ff0000", True), (Color(indexed=10), "#00ff00", False),
    (Color(indexed=64), "#000000", True), (Color(auto=True), "#000000", True),
])  # fmt: skip
def test_colors_that_excel_gives_by_number(old, new, same):
    assert compared(ink(new), font=Font(color=old)) == ([] if same else ["text color"])


@pytest.mark.parametrize("old, new, same", [
    (Color(theme=0, tint=-0.15), "#d9d9d9", True), (Color(theme=0, tint=-0.15), "#ffffff", False),
    (Color(theme=0), "#ffffff", True), (Color(theme=4), "#ffffff", False),
])  # fmt: skip
def test_fills_that_excel_gives_by_number(old, new, same):
    fill = PatternFill("solid", fgColor=old)
    assert compared(paper(new), fill=fill) == ([] if same else ["cell color"])


@pytest.mark.parametrize("old, kind, new, same", [
    ("dd/mm/yyyy", "DATE", "dd/mm/yyyy", True), ("dd/mm/yyyy", "DATE", "mm/dd/yyyy", False),
    ("mm-dd-yy", "DATE", "d/m/yyyy", True), ("[h]:mm", "TIME", "[h]:mm", True),
    ("[$-409]d mmm yyyy", "DATE", "d mmm yyyy", True), ("dd/mm/yyyy", "NUMBER", "0", False),
    ('"€"#,##0.00', "CURRENCY", "[$€]#,##0.00", True), ('"€"#,##0.00', "NUMBER", "#,##0.00", False),
    ("#,##0.00", "NUMBER", "0.00", False), ("0.00%", "PERCENT", "0.00%", True),
    ("0.0", "NUMBER", "0.00", False), ("General", "NUMBER", "General", True),
])  # fmt: skip
def test_number_formats_that_show_the_same(old, kind, new, same):
    google = {"numberFormat": {"type": kind, "pattern": new}}
    assert compared(google, number_format=old) == ([] if same else ["the number formats"])


def lost_from(data, name="a.docx", mime=DOCX):
    facts = office.read({"id": "x", "name": name, "mimeType": mime}, data, 100)
    return office.risks(facts, data) + office.unreadable(facts, data)


def with_part(data, name, raw=b"x"):
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a") as archive:
        archive.writestr(name, raw)
    return out.getvalue()


def test_what_office_writes_into_ordinary_files_is_no_risk():
    printer = with_part(excel(), "xl/printerSettings/printerSettings1.bin")
    assert lost_from(printer, "a.xlsx", XLSX) == []

    def template(d):
        kind = RELATIONSHIP_TYPE.HYPERLINK.replace("hyperlink", "attachedTemplate")
        d.part._settings_part.relate_to("file:///C:/T/Letter.dotx", kind, is_external=True)

    assert lost_from(word(more=template)) == []

    def start(d):
        side = docx.oxml.OxmlElement("w:jc")
        side.set(docx.oxml.ns.qn("w:val"), "start")
        d.paragraphs[0]._p.get_or_add_pPr().append(side)

    assert lost_from(word(more=start)) == []


def field_link(code):
    def add(d):
        p = d.add_paragraph()
        for kind, text in (("begin", ""), ("", code), ("separate", ""), ("end", "")):
            r = p.add_run()._r
            element = docx.oxml.OxmlElement("w:fldChar" if kind else "w:instrText")
            if kind:
                element.set(docx.oxml.ns.qn("w:fldCharType"), kind)
            else:
                element.text = text
            r.append(element)

    return add


def test_a_link_to_a_place_in_the_file_is_a_risk_however_it_is_written():
    assert "links to a place in the file" in lost_from(word(more=field_link('HYPERLINK \\l "a"')))
    assert lost_from(word(more=field_link(' HYPERLINK "https://e.test/a" '))) == []


def test_a_web_link_to_a_place_on_a_page_is_compared_whole():
    def linked(d):
        known = d.part.relate_to("https://e.test/p", RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
        link = docx.oxml.OxmlElement("w:hyperlink")
        link.set(docx.oxml.ns.qn("r:id"), known)
        link.set(docx.oxml.ns.qn("w:anchor"), "part")
        d.add_paragraph()._p.append(link)
        field_link('HYPERLINK "https://e.test/q" \\l "x"')(d)

    data = word(more=linked)
    assert lost_from(data) == []
    (links,) = [old for what, old, _ in office._structure(data, {}) if what == "the links"]
    assert {"https://e.test/p#part", "https://e.test/q#x"} <= links
