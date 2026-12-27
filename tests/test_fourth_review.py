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
import pytest
from docx.shared import Pt, RGBColor

from drivenorm.drive import new_http
from drivenorm.normalize import google as writing
from drivenorm.normalize import ledger, office, plan
from tests import support, test_files
from tests.support import DOCX, SHEET, committed, http_error, run
from tests.test_files import (
    GOOGLE,
    NAMES,
    OLD,
    PLACE,
    add_office,
    approve_all,
    book,
    convert_row,
    excel,
    kept,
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
    world.decide("Approved")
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
    world.decide("Approved")
    world.metas[DOC_ID]["trashed"] = True
    apply(capsys)
    assert run(capsys, "review", "--renew")[0] == 0
    assert "Everything is done" in apply(capsys)[1]


def test_renewing_asks_only_what_the_review_asked(world, home, capsys):
    put(world, SimDoc(Para.of(("a — b", look("Georgia", 31)))))
    assert len(review(world, home, capsys)) == 1
    world.decide("Approved")
    write_below(world)
    apply(capsys)
    run(capsys, "review", "--renew")
    assert {r["Judged by"] for r in world.rows()} == {"your rule"}


def test_a_rejection_just_before_renewing_is_remembered(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approved")
    write_below(world)
    apply(capsys)
    world.decide("Rejected")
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
    world.decide("Rejected")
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
    world.decide("Rejected", Where="paragraph 1")
    apply(capsys)
    run(capsys, "review", "--give-up")
    world.edit(DOC_ID, lambda d: d.tabs[0][1][""].pop(0))
    assert again(capsys)[0] == 0 and len(world.rows()) == 1


def test_a_rejection_in_the_open_review_is_taken_back_there(world, home, capsys):
    put(world, texts("a — b", "c — d"))
    review(world, home, capsys)
    world.decide("Rejected", Where="paragraph 1")
    apply(capsys)
    known = run(capsys, "rejections")[1].split()[0]
    code, said = run(capsys, "rejections", "--allow", known)
    assert code == 2 and "in the Sheet instead" in said


# --- done by hand -----------------------------------------------------------


@pytest.mark.parametrize("fixed", [True, False])
def test_done_by_hand_is_about_one_place(world, home, capsys, fixed):
    put(world, texts("alpha —", "beta —"))
    review(world, home, capsys)
    world.decide("Rejected", Where="paragraph 1")
    world.decide("Done by hand", Where="paragraph 2")
    new = "beta" if fixed else "beta, but still —"
    world.edit(DOC_ID, lambda d: d.tabs[0][1][""].__setitem__(1, Para.of((new, BODY))))
    code, said = apply(capsys)
    assert (code, "still in the file" in said) == ((0, False) if fixed else (1, True)), said


def test_done_by_hand_is_checked_in_the_converted_file(world, home, capsys, monkeypatch):
    monkeypatch.setattr(test_files, "RULES", test_files.RULES + rule(
        "placeholder", 'forbidden = ["[TBD]"]'))  # fmt: skip
    add_office(world, data=word("Sum: [TBD]"))
    review(world, home, capsys, GOOGLE)
    world.decide("Approved")
    world.decide("Done by hand", Operation=HAND)
    code, said = apply(capsys)
    assert code == 1 and "still in the file" in said and world.metas[OLD]["trashed"]


def test_a_file_that_cannot_be_checked_does_not_stop_the_others(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Done by hand")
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
    (font,) = [r for r in rows if r["Check"] == "font"]
    assert font["Where"] == "paragraph 1 to 9, paragraph 11 (“odd 0”)" and font["Places"] == "10"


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


def test_a_text_that_is_long_when_shown_is_left_to_the_person(world, home, capsys):
    put(world, texts("\u202fx" * 2300))
    rows = review(world, home, capsys, rule("hidden character", "allowed = []"))
    assert rows[0]["Operation"] == HAND and max(len(v) for v in rows[0].values()) < 5000


def test_a_group_says_what_it_does_and_a_conversion_is_not_hidden_in_one(world, home, capsys):
    for n in range(2):
        world.add(f"document-to-rename-{n}", f"Invoice {n} - May", texts("x"), "folder-Notes")
    world.add("document-to-rename-9", "Plan*", texts("x"), "folder-Notes")
    review(world, home, capsys, NAMES)
    assert [g["Group"] for g in world.rows("Groups")] == [
        "rename the file (name separator: dash with spaces) (your rule)"]  # fmt: skip
    run(capsys, "review", "--give-up")
    add_office(world, data=word("One — more"))
    review(world, home, capsys, GOOGLE)
    world.decide("Approved", tab="Groups", What="all changes of this file")
    assert "wait for a conversion" in run(capsys, "preview")[1]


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
    world.decide("Approved", Operation="replace text")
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
    world.decide("Approved")
    world.decide("Rejected", Operation=HAND)
    code, said = apply(capsys)
    assert code == 0, said


def test_what_someone_types_into_the_cell_itself_is_kept(world, home, capsys):
    put(world, book())
    review(world, home, capsys)
    world.decide("Approved", Operation="replace text")
    world.before["cells", BOOK_ID] = lambda: world.edit(
        BOOK_ID, lambda b: setattr(b.tabs["Log"][1, 0], "value", "My sentence"))  # fmt: skip
    code, said = apply(capsys)
    assert code == 1 and world.content[BOOK_ID].shows("Log", (1, 0)) == "My sentence", said


def test_taking_a_text_back_does_not_overwrite_what_someone_typed(world, home, capsys, monkeypatch):
    count = Cell(lambda b: int(b.shows("Log", (0, 0)) == "Start — end"), formula="=COUNTIF(A1)")
    put(world, book(cells={(3, 3): count}))
    review(world, home, capsys)
    world.decide("Approved", Operation="replace text")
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
    world.decide("Approved")
    assert again(capsys)[0] == 0
    assert len(world.made) == 1 and world.rows()[0]["Decision"] == "Approved"


# --- a conversion that is resumed -------------------------------------------


@pytest.mark.parametrize("trouble", ["stopped", "server"])
def test_what_is_approved_after_an_interruption_is_really_done(
    world, home, capsys, monkeypatch, trouble
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approved", Check="file format")
    world.decide("Later", Check="dash")
    if trouble == "stopped":
        stop_at(monkeypatch, capsys, "trash")
    else:
        world.fail["update", OLD] = [http_error(503)] * 5
        assert apply(capsys)[0] != 0
    world.decide("Approved", Check="dash")
    code, said = apply(capsys)
    assert code == 0, said
    assert "Start - end" in report_text(world) and reports(world) == ["Report #1"]


def test_what_is_approved_when_the_old_file_is_gone_is_not_claimed(
    world, home, capsys, monkeypatch
):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approved", Check="file format")
    world.decide("Later", Check="dash")
    stop_at(monkeypatch, capsys, "trash", after=True)
    world.decide("Approved", Check="dash")
    code, said = apply(capsys)
    assert code == 1 and "a Google file already" in said and "Start — end" in report_text(world)
    run(capsys, "review", "--renew")
    world.decide("Approved")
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
    world.decide("Approved")
    world.decide("Later", Check="location")
    stop_at(monkeypatch, capsys, "trash")
    world.decide("Approved", Check="location")
    if who == "person":
        world.metas[OLD]["parents"] = ["folder-Invoices"]
    code, said = apply(capsys)
    assert code == 0, said
    assert world.active["Report #1"]["parents"] == ["folder-Invoices"]
    assert reports(world) == ["Report #1"]


def test_a_copy_that_google_was_late_to_list_is_removed(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approved")
    world.fail["create", ""] = [committed(LOST)]
    real, late = writing.staged, iter([[]] * 4)
    monkeypatch.setattr(writing, "staged", lambda *a: next(late, None) or real(*a))
    code, said = apply(capsys)
    assert code == 0 and reports(world) == ["Report #1"], said


@pytest.mark.parametrize("step", ["raw", "trash"])
def test_a_file_that_was_locked_meanwhile_is_kept_alone(world, home, capsys, monkeypatch, step):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approved")
    stop_at(monkeypatch, capsys, step)
    world.metas[OLD]["contentRestrictions"] = [{"readOnly": True}]
    code, said = apply(capsys)
    assert code == 1 and "locked" in said and kept(world)


def test_an_unfinished_file_that_someone_works_in_is_kept(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approved")
    stop_at(monkeypatch, capsys, "edit")
    (fid,) = [i for i, m in world.metas.items() if m["name"].startswith("CONVERTING")]
    world.edit(fid, lambda d: d.tabs[0][1][""].append(Para.of("My new work")))
    code, said = apply(capsys)
    assert code == 1 and "someone changed the converted file" in said
    assert not world.metas[fid].get("trashed") and not world.metas[OLD].get("trashed")


def test_a_stop_after_the_last_step_is_not_taken_for_a_failure(world, home, capsys, monkeypatch):
    add_office(world)
    review(world, home, capsys, GOOGLE)
    world.decide("Approved")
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
    world.decide("Approved", Where="paragraph 1")
    stop_at(monkeypatch, capsys, "edit", after=True)
    run(capsys, "learn", "--refresh")
    world.decide("Approved")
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
    world.decide("Approved")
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
    world.decide("Approved")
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
    assert code == 1 and "in this folder already" in outcomes(world)[0]
