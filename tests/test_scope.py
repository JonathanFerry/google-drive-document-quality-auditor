"""Only what is in the person's own My Drive now counts and is changed: in what was learned, in
what is reported, in reviews that are open, and in every request that writes. The last audit
before 0.5.0 found the gaps."""

from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import closing

import pytest

from drivenorm.normalize import google as writing
from drivenorm.store import _digest
from tests import test_files
from tests.support import committed, http_error, run
from tests.test_fifth_audit import OUT, converted, put, stop_at, texts, theirs, unfinished
from tests.test_files import GOOGLE, OLD, PLACE, add_office, review
from tests.test_fourth_review import DOC_ID
from tests.test_normalize import apply, code_of, outcomes, touched
from tests.workspace import Para, SimDoc, look

home, world = test_files.home, test_files.world
ODD = "document-that-leaves"
TWELVE = [f"document-number-{n:03}" for n in range(12)]
GONE_QUIET = ConnectionResetError("no answer")


def leave(world, fid, how):
    if how == "deleted":
        del world.metas[fid]
    elif how == "not open to you any more":
        world.metas[fid]["ownedByMe"] = False
        world.fail["get", fid] = http_error(403, "insufficientFilePermissions")
    else:
        world.metas[fid] |= OUT[how](world)


def saved(home):
    """(what is said about the baseline, the facts by ID), as they are on the disk."""
    (path,) = home.glob("accounts/*/drive.sqlite")
    with closing(sqlite3.connect(path)) as db:
        (raw,) = db.execute("SELECT value FROM info WHERE key = 'baseline'").fetchone()
        return json.loads(raw), dict(db.execute("SELECT id, facts FROM baseline"))


def true_label(home):
    """Do the ID and the number belong to exactly what is in the baseline?"""
    info, facts = saved(home)
    return (info["baseline_id"], info["files"]) == (_digest(facts.values()), len(facts))


@pytest.fixture
def learned(world, home, capsys):
    """Twelve alike documents, and an odd one that will leave."""
    world.add(ODD, "Day #50", SimDoc(Para.of(("a — b", look("Papyrus", 12)))), "folder-Notes")
    assert run(capsys, "learn")[0] == 0
    return saved(home)


# --- what was learned from a file goes when the file goes --------------------

GONE = [*OUT, "deleted", "not open to you any more"]


@pytest.mark.parametrize("how", GONE)
@pytest.mark.parametrize("command", ["check --all", "check a link", "check a file", "baseline"])
def test_a_file_that_left_does_not_count_any_more(
    world, home, capsys, learned, how, command, tmp_path
):
    info, facts = learned
    assert "Papyrus" in facts[ODD]
    leave(world, ODD, how)
    out = tmp_path / "report.json"
    if command == "baseline":
        code, said = run(capsys, "baseline")
        assert "Baseline of 12 files" in said and "1 files were taken out since" in said
    else:
        what = {"check --all": "--all", "check a link": TWELVE[0], "check a file": local(tmp_path)}
        code, said = run(capsys, "check", what[command], "--json", out)
        told = json.loads(out.read_text("utf-8"))["baseline"]
        assert (told["files"], told["left_out"], told["origin"]) == (12, 1, info["baseline_id"])
        assert told["baseline_id"] == saved(home)[0]["baseline_id"] != info["baseline_id"]
    assert code == 0 and "no longer in your own My Drive" in said, said
    del facts[ODD]
    assert saved(home)[1] == facts and true_label(home)  # the others stay as they were learned


def local(tmp_path):
    data = test_files.word()
    path = tmp_path / "Report.docx"
    path.write_bytes(data)
    return path


def test_the_habit_changes_with_the_files_that_leave(world, home, capsys):
    """Seven of the twelve go to a new owner, and then nothing is unusual about the font."""
    world.add(ODD, "Day #50", SimDoc(Para.of(("a - b", look("Papyrus", 12)))), "folder-Notes")
    run(capsys, "learn")
    assert "Papyrus" in run(capsys, "check", ODD)[1]
    for fid in TWELVE[:7]:
        world.metas[fid]["ownedByMe"] = False
    said = run(capsys, "check", ODD)[1]
    assert "Papyrus" not in said and "7 files of your baseline" in said


def test_what_changed_in_the_files_that_stay_is_not_learned(world, home, capsys, learned):
    world.edit(TWELVE[0], lambda d: d.tabs[0][1][""].append(Para.of(("x — y", look("Impact")))))
    world.add("document-that-is-new", "Day #60", texts("New."), "folder-Notes")
    leave(world, ODD, "of someone else")
    run(capsys, "check", "--all")
    facts = dict(learned[1])
    del facts[ODD]
    assert saved(home)[1] == facts


# --- not knowing is not the same as gone -------------------------------------

UNKNOWN = {
    "a server error": [http_error(500)] * 9,
    "a lost connection": [GONE_QUIET] * 9,
    "too many requests": [http_error(429)] * 19,
    "a refusal of another kind": [http_error(403, "domainPolicy")] * 3,
}


@pytest.mark.parametrize("why", UNKNOWN)
@pytest.mark.parametrize("what", ["--all", TWELVE[0]])
def test_without_an_answer_nothing_is_forgotten_or_compared(
    world, home, capsys, learned, why, what, tmp_path
):
    leave(world, ODD, "of someone else")
    world.fail["get", ODD] = list(UNKNOWN[why])
    out = tmp_path / "report.csv"
    code, _ = run(capsys, "check", what, "--csv", out)
    assert code in (2, 3) and not out.exists() and saved(home) == learned


@pytest.mark.parametrize("how", ["incomplete", "the second page fails"])
def test_half_a_list_is_no_list(world, home, capsys, learned, monkeypatch, how):
    leave(world, ODD, "of someone else")
    real, pages = world._list, []

    def listed(q="", **more):
        request = real(q, **more)
        go = request.answer

        def answer():
            pages.append(1)
            if how != "incomplete" and more.get("pageToken"):
                raise http_error(500)
            return go() | ({"incompleteSearch": True} if how == "incomplete" else {})

        request.answer = answer
        return request

    monkeypatch.setattr(world, "_list", listed)
    assert run(capsys, "check", "--all")[0] in (2, 3)
    assert pages and saved(home) == learned


def test_a_file_that_the_list_only_forgot_still_counts(world, home, capsys, learned, monkeypatch):
    real = world._list

    def listed(q="", **more):
        request = real(q, **more)
        go = request.answer

        def answer():
            page = go()
            page["files"] = [f for f in page["files"] if f["id"] != ODD]
            return page

        request.answer = answer
        return request

    monkeypatch.setattr(world, "_list", listed)
    assert run(capsys, "check", TWELVE[0])[0] == 0
    assert saved(home) == learned


# --- every report names the baseline that was used ---------------------------


def test_every_report_names_the_baseline_that_was_used(world, home, capsys, learned, tmp_path):
    """The file leaves right before the very run that makes the report."""
    leave(world, ODD, "of someone else")
    paths = tmp_path / "r.csv", tmp_path / "r.json"
    code, said = run(capsys, "check", "--all", "--sheet", "--csv", paths[0], "--json", paths[1])
    assert code == 0, said
    fid = saved(home)[0]["baseline_id"]
    assert fid != learned[0]["baseline_id"] and true_label(home)
    assert f"baseline {fid}" in said and learned[0]["baseline_id"] not in said
    rows = list(csv.DictReader(paths[0].read_text("utf-8-sig").splitlines()))
    assert {r["Baseline"] for r in rows} == {fid}
    told = json.loads(paths[1].read_text("utf-8"))["baseline"]
    assert (told["baseline_id"], told["files"]) == (fid, 12)
    (sheet,) = world.made
    about = dict(r[:2] for r in world.grids[sheet["id"]]["About"])
    assert about["Baseline"].startswith(f"{fid}, 12 files, ")
    assert learned[0]["baseline_id"] in about["Baseline without"]


def test_leaving_one_by_one_or_together_gives_the_same_baseline(world, home, capsys, learned):
    for fid in (TWELVE[3], ODD):
        world.metas[fid]["ownedByMe"] = False
        run(capsys, "check", TWELVE[0])
    one_by_one = saved(home)
    world.metas[TWELVE[3]]["ownedByMe"] = world.metas[ODD]["ownedByMe"] = True
    run(capsys, "learn", "--refresh")
    assert saved(home)[0]["baseline_id"] == learned[0]["baseline_id"]
    world.metas[TWELVE[3]]["ownedByMe"] = world.metas[ODD]["ownedByMe"] = False
    run(capsys, "check", TWELVE[0])
    assert saved(home)[0]["baseline_id"] == one_by_one[0]["baseline_id"]


def test_a_baseline_that_is_not_the_one_its_id_says_is_refused(world, home, capsys, learned):
    (path,) = home.glob("accounts/*/drive.sqlite")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM baseline WHERE id = ?", (TWELVE[0],))
    code, said = run(capsys, "check", "--all")
    assert code == 2 and "learn --refresh" in said
    assert run(capsys, "learn", "--refresh")[0] == 0 and true_label(home)
    assert run(capsys, "check", "--all")[0] == 0


# --- reviews from before a file left -----------------------------------------


@pytest.fixture
def approved(world, home, capsys):
    """Approved: a font that is only unusual, and a dash that breaks a rule."""
    odd = SimDoc(Para.of(("a — b", look("Papyrus", 12))))
    world.add(DOC_ID, "Day #50", odd, "folder-Notes")
    (home / "rules.toml").write_text('[[rule]]\nfeature = "dash"\nallowed = ["hyphen"]\n', "utf-8")
    assert run(capsys, "learn")[0] == 0
    assert run(capsys, "review", DOC_ID)[0] == 0
    assert {(r["Check"], r["Judged by"]) for r in world.rows()} == {
        ("font", "baseline"), ("dash", "your rule")}  # fmt: skip
    world.decide("Approve")
    world.writes.clear()
    return world


def test_an_approval_that_rested_on_files_that_left_is_not_carried_out(approved, home, capsys):
    for fid in TWELVE[:7]:
        approved.metas[fid]["ownedByMe"] = False
    code, said = run(capsys, "preview")
    assert code == 0 and "make these 1 changes" in said and "rested on files" in said
    assert "Papyrus" not in said
    code, _ = run(capsys, "apply", "--confirm", code_of(said))
    doc = approved.content[DOC_ID]
    assert code == 1 and doc.text == "a - b\n"  # the rule holds without any file
    assert "Papyrus" in json.dumps(doc.json())
    assert sorted(o.partition(":")[0] for o in outcomes(approved)) == [
        "applied and verified", "out of date"]  # fmt: skip
    assert run(capsys, "review", "--renew")[0] == 0  # nothing to propose without the habit
    assert any(o.startswith("replaced") for o in outcomes(approved))


def test_an_approval_that_still_follows_is_carried_out(approved, home, capsys):
    """One of the twelve goes, and the habit is the same without it."""
    del approved.metas[TWELVE[0]]
    code, said = apply(capsys)
    assert code == 0, said
    assert "Papyrus" not in json.dumps(approved.content[DOC_ID].json())


def test_an_approval_waits_when_the_scope_is_not_known(approved, home, capsys):
    code = code_of(run(capsys, "preview")[1])
    approved.metas[TWELVE[0]]["ownedByMe"] = False
    approved.fail["get", TWELVE[0]] = [http_error(500)] * 99
    assert run(capsys, "preview")[0] == 2
    assert run(capsys, "apply", "--confirm", code)[0] == 2
    assert touched(approved) == []


def test_new_names_still_follow_or_not(world, home, capsys):
    """A name can come from several findings at once, and each of them has to hold."""
    for n, fid in enumerate(TWELVE):
        world.metas[fid]["name"] = f"Trip: Day {n + 100}"
    world.add(DOC_ID, "Trip - Day 7*", texts("x"), "folder-Notes")
    (home / "rules.toml").write_text("", "utf-8")
    run(capsys, "learn")
    run(capsys, "review", DOC_ID)
    rows = [r for r in world.rows() if r["Operation"] == "rename the file"]
    assert rows and {r["Judged by"] for r in rows} == {"baseline"}
    world.decide("Approve", Operation="rename the file")
    del world.metas[TWELVE[0]]
    assert "make these 1 changes" in run(capsys, "preview")[1]
    for fid in TWELVE[1:8]:
        world.metas[fid]["ownedByMe"] = False
    code, _ = apply(capsys)
    assert code == 1 and world.metas[DOC_ID]["name"] == "Trip - Day 7*"


def test_a_converted_file_goes_on_counting(world, home, capsys):
    """Its Office file goes to the trash through this tool, which is no loss of a file."""
    add_office(world)
    put(world, texts("a — b"))
    review(world, home, capsys, GOOGLE)
    before, facts = saved(home)
    world.decide("Approve", Operation="convert to a Google file")
    apply(capsys)
    assert world.metas[OLD]["trashed"]
    assert run(capsys, "check", "--all")[0] == 0
    info, now = saved(home)
    assert info == before and OLD not in now and true_label(home)
    assert sorted(now.values()) == sorted(facts.values())
    code, said = run(capsys, "preview")  # and the review goes on
    assert code == 0, said


# --- moving a file: also where it goes to -------------------------------------

INVOICE = "document-to-move-it"
CLOSED = {
    "went to someone else": lambda f, w: f.update(parents=[theirs(w)]),
    "has another owner": lambda f, w: f.update(ownedByMe=False),
    "is in a shared drive": lambda f, w: f.update(driveId="shared-drive-1", parents=[]),
    "was shared": lambda f, w: f.update(shared=True),
    "is in the trash": lambda f, w: f.update(trashed=True),
}


@pytest.fixture
def moving(world, home, capsys):
    world.metas["folder-Years"] = world.metas["folder-Invoices"] | {
        "id": "folder-Years", "name": "Years", "parents": ["root"]}  # fmt: skip
    world.metas["folder-Invoices"]["parents"] = ["folder-Years"]
    world.add(INVOICE, "Invoice 7", texts("x"), "folder-Notes")
    rows = review(world, home, capsys, PLACE.replace('"Invoices"', '"Years/Invoices"'))
    assert [r["Operation"] for r in rows] == ["move the file"]
    world.decide("Approve")
    return world


def after_the_first_look(monkeypatch, event):
    """``event`` happens between the checks and the request that writes."""
    real = writing.namesakes

    def namesakes(*args):
        found = real(*args)
        event()
        return found

    monkeypatch.setattr(writing, "namesakes", namesakes)


@pytest.mark.parametrize("what", CLOSED)
@pytest.mark.parametrize("folder", ["folder-Invoices", "folder-Years"])
def test_the_new_folder_is_looked_up_right_before_the_move(
    moving, capsys, monkeypatch, what, folder
):
    if folder == "folder-Years" and what != "went to someone else":
        moving.metas["folder-Years"]["ownedByMe"] = True
        folder = "folder-Invoices"
    after_the_first_look(monkeypatch, lambda: CLOSED[what](moving.metas[folder], moving))
    code, said = apply(capsys)
    assert code == 1 and touched(moving) == [], said
    assert moving.metas[INVOICE]["parents"] == ["folder-Notes"]
    assert outcomes(moving)[0].startswith("out of date")


@pytest.mark.parametrize("what", CLOSED)
@pytest.mark.parametrize("error", [http_error(503), http_error(429), GONE_QUIET])
def test_the_new_folder_is_looked_up_before_a_second_attempt_too(moving, capsys, what, error):
    moving.before["update", INVOICE] = lambda: CLOSED[what](moving.metas["folder-Invoices"], moving)
    moving.fail["update", INVOICE] = [error]
    code, said = apply(capsys)
    assert code == 1 and touched(moving) == [], said
    assert moving.calls.count(("update", INVOICE)) == 1
    assert moving.metas[INVOICE]["parents"] == ["folder-Notes"]


def test_a_folder_that_leaves_in_the_moment_of_the_move_is_noticed(moving, capsys):
    """Google offers no way to close this moment. So it is looked at afterwards and said."""
    moving.before["update", INVOICE] = lambda: CLOSED["was shared"](
        moving.metas["folder-Invoices"], moving
    )
    code, said = apply(capsys)
    assert code == 1 and "Look where the file is now" in said
    assert outcomes(moving)[0].startswith("not verified")


# --- converting a file: where the new one is made, and what goes to the trash -

FAR = {
    "the file has another owner": lambda w: w.metas[OLD].update(ownedByMe=False),
    "the file is elsewhere": lambda w: w.metas[OLD].update(parents=[theirs(w)]),
    "its folder is elsewhere": lambda w: w.metas["folder-Notes"].update(parents=[theirs(w)]),
    "the file is in another folder": lambda w: w.metas[OLD].update(parents=["folder-Invoices"]),
    "the file has new contents": lambda w: w.metas[OLD].update(md5Checksum="md5 of newer work"),
}


@pytest.mark.parametrize("how", FAR)
def test_nothing_is_made_next_to_an_office_file_that_left(world, home, capsys, monkeypatch, how):
    converted(world, home, capsys)
    after_the_first_look(monkeypatch, lambda: FAR[how](world))
    made = len(world.made)
    code, said = apply(capsys)
    assert code == 1 and len(world.made) == made, said
    assert touched(world) == [] and not world.metas[OLD].get("trashed")


@pytest.mark.parametrize("how", FAR)
@pytest.mark.parametrize("error", [http_error(503), http_error(429)])
def test_a_second_attempt_to_convert_looks_again(world, home, capsys, how, error):
    converted(world, home, capsys)
    world.before["create", ""] = lambda: FAR[how](world)
    world.fail["create", ""] = [error]
    made = len(world.made)
    code, said = apply(capsys)
    assert code == 1 and len(world.made) == made, said
    assert not world.metas[OLD].get("trashed")


@pytest.mark.parametrize("where", ["in a folder of someone else", "in a shared drive",
                                   "of someone else"])  # fmt: skip
def test_an_unfinished_file_is_only_thrown_away_in_your_own_drive(
    world, home, capsys, monkeypatch, where
):
    """The mark that this tool put on it is not enough."""
    converted(world, home, capsys)
    stop_at(monkeypatch, capsys, "stage", after=True)
    fid = unfinished(world)
    world.metas[fid] |= OUT[where](world)
    world.writes.clear()
    code, said = apply(capsys)
    assert code == 1 and ("update", fid) not in world.writes, said
    assert not world.metas[fid].get("trashed") and not world.metas[OLD].get("trashed")
    assert "left where it is" in said and "CONVERTING" in said


def test_a_second_copy_outside_is_left_and_named(world, home, capsys, monkeypatch):
    """Google made it, lost the answer and lists it late. By then it is somewhere else."""
    converted(world, home, capsys)
    world.fail["create", ""] = [committed(http_error(500))]
    real, hidden = writing.wait_for_staged, []

    def late(writer, key):
        hidden.append(unfinished(world))
        world.metas[hidden[0]]["parents"] = [theirs(world)]
        return None

    monkeypatch.setattr(writing, "wait_for_staged", late)
    code, said = apply(capsys)
    monkeypatch.setattr(writing, "wait_for_staged", real)
    assert code == 1 and not world.metas[hidden[0]].get("trashed"), said
    assert not world.metas[OLD].get("trashed")


@pytest.mark.parametrize("again", [False, True], ids=["at once", "by the next run"])
@pytest.mark.parametrize("how", ["its folder is elsewhere", "the file has another owner"])
def test_an_office_file_is_only_taken_out_of_the_trash_of_your_own_drive(
    world, home, capsys, monkeypatch, how, again
):
    converted(world, home, capsys)
    world.before["update", OLD] = lambda: world.metas[OLD].update(md5Checksum="md5 of newer work")
    real = writing.trash

    def trash(writer, fid, look):
        meta = real(writer, fid, look)
        if fid == OLD:
            FAR[how](world)
            if again:
                raise KeyboardInterrupt
        return meta

    monkeypatch.setattr(writing, "trash", trash)
    code, said = apply(capsys)
    if again:
        assert code == 130
        monkeypatch.setattr(writing, "trash", real)
        code, said = apply(capsys)
    assert code == 1 and world.metas[OLD]["trashed"], said
    assert "Restore it yourself" in said and outcomes(world)[0].startswith("not verified")
    assert world.writes.count(("update", OLD)) == 1  # it went there, and nothing else


# --- the Sheets of this tool are something else --------------------------------


def test_the_review_sheet_is_cleaned_up_wherever_it_is(world, home, capsys):
    """It is told by its ID and by the review it belongs to, and the normal sign-in is enough:
    that one can't touch any file that this tool did not make."""
    put(world, texts("a — b"))
    review(world, home, capsys)
    sheet = world.sheet
    world.metas[sheet]["parents"] = [theirs(world)]
    assert run(capsys, "review", "--give-up")[0] == 0
    assert world.metas[sheet]["trashed"] and touched(world) == []


@pytest.mark.parametrize("change", [{"ownedByMe": False}, {"properties": {}}])
def test_a_sheet_that_is_not_certain_to_be_the_review_stays(world, home, capsys, change):
    put(world, texts("a — b"))
    review(world, home, capsys)
    sheet = world.sheet
    world.metas[sheet] |= change
    assert "not moved to the trash" in run(capsys, "review", "--give-up")[1]
    assert not world.metas[sheet].get("trashed")
