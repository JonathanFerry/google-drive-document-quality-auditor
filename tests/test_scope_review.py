"""What a review of the scope checks found, each as it was shown to go wrong."""

from __future__ import annotations

import json

import pytest

from drivenorm import drive
from drivenorm.normalize import google as writing
from tests import test_files
from tests.support import committed, http_error, run
from tests.test_fifth_audit import converted, put, stop_at, texts, unfinished
from tests.test_files import OLD, PLACE, review
from tests.test_fourth_review import BOOK_ID, DOC_ID, type_in
from tests.test_normalize import apply, code_of, outcomes, touched
from tests.test_scope import TWELVE, approved, saved
from tests.workspace import Cell, SimBook

home, world = test_files.home, test_files.world
__all__ = ["approved"]


# --- a converted file that is used again holds only what is approved now ---


def test_a_change_that_was_rejected_later_is_not_in_the_converted_file(
    world, home, capsys, monkeypatch
):
    converted(world, home, capsys)
    world.fail["create", ""] = [committed(http_error(500))]
    real, hidden = writing.wait_for_staged, []

    def late(writer, key):  # Google lists the first copy too late, and someone works in it
        hidden.append(unfinished(world))
        type_in(world, hidden[0])

    monkeypatch.setattr(writing, "wait_for_staged", late)
    apply(capsys)
    monkeypatch.setattr(writing, "wait_for_staged", real)
    assert not world.metas[OLD].get("trashed")
    world.metas[hidden[0]]["trashed"] = True  # as the message asks
    world.decide("Reject", Check="dash")
    apply(capsys)
    new = world.active["Report #1"]["id"]
    assert "Start \u2014 end" in world.content[new].text and world.metas[OLD].get("trashed")


def test_with_the_office_file_in_the_trash_it_is_said_and_not_finished(world, home, capsys):
    converted(world, home, capsys)

    def renamed():
        (fid,) = [i for i, m in world.metas.items() if m["name"].startswith("CONVERTING")]
        world.metas[fid]["name"] = "Something else"

    world.before["update", OLD] = renamed
    apply(capsys)
    (fid,) = [i for i, m in world.metas.items() if m["name"] == "Something else"]
    world.metas[fid]["name"] = "CONVERTING - Report #1"
    world.metas[OLD]["trashed"] = True  # by the person
    world.decide("Reject", Check="dash")
    said = apply(capsys)[1]
    assert "holds a change that is not approved any more" in said
    assert world.metas[fid]["name"].startswith("CONVERTING")
    world.metas[OLD]["trashed"] = False  # as the message asks
    apply(capsys)
    new = world.active["Report #1"]["id"]
    assert new != fid and "Start \u2014 end" in world.content[new].text


# --- a conversion is no loss for the baseline, however it is interrupted ---


@pytest.mark.parametrize("how", ["after the trash", "unveil", "error", "connection"])
def test_an_interrupted_conversion_keeps_its_say(world, home, capsys, monkeypatch, how):
    converted(world, home, capsys)
    before, facts = saved(home)
    assert OLD in facts
    code = code_of(run(capsys, "preview")[1])
    with monkeypatch.context() as patch:
        if how == "after the trash":
            real = writing.trash

            def trash(writer, fid, look):
                done = real(writer, fid, look)
                if fid == OLD:
                    raise KeyboardInterrupt
                return done

            patch.setattr(writing, "trash", trash)
        elif how == "unveil":

            def unveil(*_):
                raise KeyboardInterrupt

            patch.setattr(writing, "unveil", unveil)
        else:
            get = drive.Drive.get_file

            def get_file(self, fid):
                if fid.startswith("made-by"):
                    raise http_error(500) if how == "error" else drive.ConnectionLost("x")
                return get(self, fid)

            patch.setattr(drive.Drive, "get_file", get_file)
        run(capsys, "apply", "--confirm", code)
    assert world.metas[OLD].get("trashed")
    said = run(capsys, "preview")[1]
    if "--confirm" in said:
        run(capsys, "apply", "--confirm", code_of(said))
    run(capsys, "check", "--all")
    info, now = saved(home)
    assert info == before and OLD not in now and len(now) == len(facts)


def test_a_conversion_that_is_taken_back_gives_the_say_back(world, home, capsys, monkeypatch):
    converted(world, home, capsys)
    before, _ = saved(home)
    world.fail["update", OLD] = http_error(403, "no")
    apply(capsys)
    info, now = saved(home)
    assert not world.metas[OLD].get("trashed") and info == before and OLD in now


# --- what was sent and never arrived is judged again ---


def test_a_change_that_never_arrived_is_not_sent_when_its_reason_is_gone(
    approved, home, capsys, monkeypatch
):
    stop_at(monkeypatch, capsys, "edit")
    for fid in TWELVE[:8]:
        approved.metas[fid]["ownedByMe"] = False
    said = run(capsys, "preview")[1]
    assert "it is not sent again" in said
    run(capsys, "apply", "--confirm", code_of(said))
    assert "Papyrus" in json.dumps(approved.content[DOC_ID].json())
    assert any(o.startswith("out of date") for o in outcomes(approved))


@pytest.mark.parametrize("step", ["rename", "move", "stage"])
def test_what_was_stopped_before_it_was_sent_is_still_done(world, home, capsys, monkeypatch, step):
    """With its reason in place, an interruption costs nothing."""
    if step == "stage":
        converted(world, home, capsys)
    elif step == "move":
        world.add("document-to-move-it", "Invoice 7", texts("x"), "folder-Notes")
        review(world, home, capsys, PLACE)
    else:
        world.add("document-to-rename", "Day (77)", texts("x"), "folder-Notes")
        rule = '[[rule]]\nfeature = "name numbering"\nallowed = ["#1"]\n'
        review(world, home, capsys, rule)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, step)
    assert touched(world) == []
    apply(capsys)
    if step == "stage":
        assert world.metas[OLD].get("trashed") and "Report #1" in world.active
    elif step == "move":
        assert world.metas["document-to-move-it"]["parents"] == ["folder-Invoices"]
    else:
        assert world.metas["document-to-rename"]["name"] == "Day #77"


# --- a move goes to the folder that was shown ---


@pytest.mark.parametrize("change", [{"name": "Other Papers"}, {"parents": ["folder-Archive"]}])
def test_a_folder_that_became_another_one_gets_nothing(world, home, capsys, change):
    world.folder("Archive")
    world.add("document-to-move-it", "Invoice 7", texts("x"), "folder-Notes")
    review(world, home, capsys, PLACE)
    world.decide("Approve")
    world.metas["folder-Invoices"].update(change)
    apply(capsys)
    assert touched(world) == []
    assert any("another name or place" in o for o in outcomes(world)), outcomes(world)


# --- the owner is the last thing that is looked up ---


def test_a_spreadsheet_that_is_given_away_while_its_cells_are_read_is_left_alone(
    world, home, capsys
):
    put(world, SimBook({"Log": {(0, 0): Cell("a \u2014 b")}}))
    review(world, home, capsys)
    world.decide("Approve")
    world.before["cells", BOOK_ID] = lambda: world.metas[BOOK_ID].update(ownedByMe=False)
    apply(capsys)
    assert touched(world) == []


# --- an Office file in another folder is another matter, also after an interruption ---


def test_an_office_file_that_moved_after_an_interruption_is_not_converted(
    world, home, capsys, monkeypatch
):
    converted(world, home, capsys)
    stop_at(monkeypatch, capsys, "stage")
    world.metas[OLD]["parents"] = ["folder-Invoices"]
    apply(capsys)
    assert not world.metas[OLD].get("trashed") and "Report #1" not in world.active


# --- two things that go wrong one after the other ---


def test_a_run_that_dies_while_it_clears_up_costs_no_say(world, home, capsys, monkeypatch):
    converted(world, home, capsys)
    before, _ = saved(home)
    code = code_of(run(capsys, "preview")[1])
    world.fail["update", OLD] = [http_error(403, "no")]
    real = writing.trash

    def trash(writer, fid, look):
        done = real(writer, fid, look)
        if fid != OLD:
            raise KeyboardInterrupt
        return done

    with monkeypatch.context() as patch:
        patch.setattr(writing, "trash", trash)
        run(capsys, "apply", "--confirm", code)
    assert not world.metas[OLD].get("trashed")
    run(capsys, "preview")
    assert saved(home)[0] == before and OLD in saved(home)[1]


def test_the_person_may_keep_the_office_file(world, home, capsys, monkeypatch):
    converted(world, home, capsys)
    before, _ = saved(home)
    stop_at(monkeypatch, capsys, "trash")
    fid = unfinished(world)
    type_in(world, fid)
    assert "move the other to the trash" in apply(capsys)[1]
    world.metas[fid]["trashed"] = True  # as the message asks
    run(capsys, "preview")
    assert saved(home)[0] == before and OLD in saved(home)[1]


def test_the_person_may_go_back_to_the_office_file_later(world, home, capsys):
    converted(world, home, capsys)
    before, _ = saved(home)
    apply(capsys)
    world.metas[world.active["Report #1"]["id"]]["trashed"] = True
    world.metas[OLD]["trashed"] = False
    run(capsys, "check", "--all")
    assert saved(home)[0] == before and OLD in saved(home)[1]


@pytest.mark.parametrize("call", ["doc", "get"])
def test_never_are_both_files_in_the_trash(world, home, capsys, monkeypatch, call):
    converted(world, home, capsys)
    stop_at(monkeypatch, capsys, "edit")
    fid = unfinished(world)
    world.before[call, fid] = lambda: world.metas[OLD].update(trashed=True)
    apply(capsys)
    assert not (world.metas[OLD].get("trashed") and world.metas[fid].get("trashed"))


def test_a_rejected_conversion_is_undone_and_not_forgotten(world, home, capsys, monkeypatch):
    """The Office file went to the trash, and then nobody could look at it."""
    converted(world, home, capsys)
    before, _ = saved(home)
    code = code_of(run(capsys, "preview")[1])
    real, told = writing.details, []

    def details(drive, fid):
        if fid == OLD and world.metas[OLD].get("trashed") and not told:
            told.append(fid)
            raise http_error(403, "no")
        return real(drive, fid)

    with monkeypatch.context() as patch:
        patch.setattr(writing, "details", details)
        assert "that is looked at first" in run(capsys, "apply", "--confirm", code)[1]
    type_in(world, unfinished(world))  # so the next run can't finish it
    world.metas[OLD]["trashed"] = True
    apply(capsys)
    for check in ("dash", "file format"):
        world.decide("Reject", Check=check)
    said = apply(capsys)[1]
    assert not world.metas[OLD]["trashed"] and "CONVERTING" in said  # the person worked in it
    world.metas[unfinished(world)]["trashed"] = True
    apply(capsys)
    assert not world.metas[OLD]["trashed"] and "Report #1.docx" in world.active
    assert saved(home)[0] == before and OLD in saved(home)[1]
