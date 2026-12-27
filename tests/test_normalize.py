"""The whole way from finding to finished: review, decide, preview, apply, verify, clean up."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing

import pytest

from drivenorm import drive
from drivenorm.normalize import google as writing
from drivenorm.normalize.ledger import Ledger
from tests.support import committed, http_error, run
from tests.workspace import Para, SimDoc, Workspace, look, sign_in

RULES = """
[[rule]]
feature = "dash"
allowed = ["hyphen"]

[[rule]]
feature = "font"
allowed = ["Georgia"]
"""
BODY, OTHER = look("Georgia", 12), look("Comic Sans MS", 12)
ODD = "document-with-faults"
LOST = ConnectionResetError("gone")


def faulty():
    return SimDoc(
        Para.of(("One 😀 — two — three.", BODY)),
        Para.of(("Some ", BODY), ("words in another font", OTHER), (".", BODY)),
        Para.of(("Closed—shut", BODY)),
    )


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def world(home, monkeypatch, capsys):
    """A Drive of alike documents, and one with four things to put right."""
    google = Workspace()
    notes = google.folder("Notes")
    for n in range(14):
        google.add(f"document-number-{n:03}", f"Day #{n}",
                   SimDoc(Para.of((f"Entry {n} - fine.", BODY))), notes)  # fmt: skip
    google.add(ODD, "Day #99", faulty(), notes)
    sign_in(monkeypatch, home, google)
    (home / "rules.toml").write_text(RULES, "utf-8")
    code, said = run(capsys, "learn")
    assert code == 0, said
    return google


@pytest.fixture
def reviewed(world, capsys):
    code, said = run(capsys, "review", "--all")
    assert code == 0, said
    assert touched(world) == []
    world.writes.clear()
    return world


def touched(google):
    """Requests that changed a file of the person."""
    return [w for w in google.writes if w[1] and not w[1].startswith("made-by-tool")]


def code_of(said):
    return re.search(r"--confirm (\w+)", said)[1]


def apply(capsys):
    code, said = run(capsys, "preview")
    assert code == 0, said
    return run(capsys, "apply", "--confirm", code_of(said))


def outcomes(google):
    return [r["Outcome"] for r in google.rows()]


def ledger_of(home):
    (path,) = home.glob("accounts/*/changes.sqlite")
    return path


# --- the normal way ---------------------------------------------------------


def test_approved_changes_are_made_in_the_same_file_and_the_sheet_goes(world, home, capsys):
    before = dict(world.metas[ODD])
    baseline = run(capsys, "baseline")[1]
    run(capsys, "review", "--all")
    rows = world.rows()
    assert {(r["Now"], r["Proposed"]) for r in rows} == {
        ("One 😀 — two — three.", "One 😀 - two - three."),
        ("Closed—shut", "Closed - shut"),
        ("Comic Sans MS", "Georgia"),
    }
    assert {r["Judged by"] for r in rows} == {"your rule"}
    assert {r["Decision"] for r in rows} == {""} and {r["File"] for r in rows} == {"Day #99"}
    sheet = world.sheet
    world.decide("Approved")
    code, said = apply(capsys)
    assert code == 0, said
    doc = world.content[ODD]
    assert doc.text == "One 😀 - two - three.\nSome words in another font.\nClosed - shut\n"
    for p in doc.paragraphs(doc.tabs[0][1][""]):
        fonts = [style.get("weightedFontFamily", {}).get("fontFamily") for _, style in p.chars]
        assert set(fonts) <= {"Georgia", None}  # None takes the font of normal text: Georgia
    after = dict(world.metas[ODD])
    for meta in (before, after):
        del meta["modifiedTime"]
        meta.pop("properties", None)
    assert before == after  # its ID, link, folder, name and sharing
    assert world.metas[sheet]["trashed"] and "in the trash" in said
    assert len(world.active) == 15  # no copies
    assert "0 differences left" in said
    # One request for one file, in one step.
    assert touched(world) == [("docs batch", ODD)]
    assert run(capsys, "baseline")[1] == baseline  # not learned anew
    # The record stays, the texts do not.
    raw = ledger_of(home).read_bytes() + b"".join(
        p.read_bytes() for p in ledger_of(home).parent.glob("changes.sqlite-*"))  # fmt: skip
    with closing(sqlite3.connect(ledger_of(home))) as db:
        held = db.execute("SELECT proposal, edits FROM items").fetchall()
    assert set(held) == {("", "[]")} and b"Closed" not in raw
    history = run(capsys, "history")[1]
    assert history.count("applied and verified") == 3 and "Version history" in history
    assert "There is nothing to propose" in run(capsys, "review", "--all")[1]


def test_nothing_is_changed_by_filling_in_the_sheet_or_by_a_preview(reviewed, capsys):
    reviewed.decide("Approved")
    assert run(capsys, "preview")[0] == 0
    assert run(capsys, "check", "--all")[0] == 0
    assert reviewed.writes == []


def test_apply_needs_the_code_of_a_preview_of_these_decisions(reviewed, capsys):
    reviewed.decide("Approved", Check="font")
    code = code_of(run(capsys, "preview")[1])
    assert run(capsys, "apply")[0] == 2
    assert run(capsys, "apply", "--confirm", "00000000")[0] == 2
    reviewed.decide("Approved", Check="dash")  # after the preview
    status, said = run(capsys, "apply", "--confirm", code)
    assert status == 2 and "are not the ones" in said
    assert reviewed.writes == []


def test_the_preview_shows_every_change(reviewed, capsys):
    reviewed.decide("Approved")
    said = run(capsys, "preview")[1]
    assert "Closed—shut" in said and "Closed - shut" in said and "Notes/Day #99" in said


def test_mixed_decisions_in_one_document(reviewed, capsys):
    reviewed.decide("Approved", Now="Closed—shut")
    reviewed.decide("Rejected", Check="font")
    reviewed.decide("Later", Where="paragraph 1")
    code, said = apply(capsys)
    assert code == 1, said
    doc = reviewed.content[ODD]
    assert "One 😀 — two — three." in doc.text and "Closed - shut" in doc.text
    assert "Comic Sans MS" in json.dumps(doc.json())
    assert {r["Now"]: r["Outcome"] for r in reviewed.rows()} == {
        "One 😀 — two — three.": "pending",
        "Closed—shut": "applied and verified",
        "Comic Sans MS": "rejected",
    }
    assert reviewed.sheet  # it stays: something is still open
    # What was put off is approved later. The tool's own change did not make it stale.
    reviewed.decide("Approved", Where="paragraph 1")
    code, said = apply(capsys)
    assert code == 0, said
    assert "One 😀 - two - three." in doc.text or "One 😀 - two" in reviewed.content[ODD].text


@pytest.mark.parametrize("answer", ["", "Later", "yes", "=TRUE", "Approved?"])
def test_only_the_word_approved_approves(reviewed, capsys, answer):
    reviewed.decide(answer)
    code, _ = apply(capsys)
    assert code == 1 and reviewed.sheet and touched(reviewed) == []
    assert set(outcomes(reviewed)) == {"pending"}


def test_only_rejections_leave_the_files_alone_and_end_the_review(world, home, capsys):
    (home / "write-token.json").unlink()  # nothing here needs it
    run(capsys, "review", "--all")
    sheet = world.sheet
    world.decide("Rejected")
    code, said = apply(capsys)
    assert code == 0, said
    assert touched(world) == [] and world.metas[sheet]["trashed"]
    assert run(capsys, "rejections")[1].count("Day #99") == 3


# --- groups -----------------------------------------------------------------


def test_a_group_decides_its_members_and_an_own_decision_comes_first(reviewed, capsys):
    groups = {r["Group"]: r for r in reviewed.rows("Groups")}
    assert set(groups) == {"dash: em dash → hyphen (your rule)", "Notes/Day #99"}
    reviewed.decide("Approved", "Groups", Group="dash: em dash → hyphen (your rule)")
    reviewed.decide("Later", Now="Closed—shut")
    assert apply(capsys)[0] == 1
    text = reviewed.content[ODD].text
    assert "One 😀 - two - three." in text and "Closed—shut" in text


def test_groups_that_disagree_decide_nothing(reviewed, capsys):
    reviewed.decide("Approved", "Groups", What="all changes of this kind")
    reviewed.decide("Rejected", "Groups", What="all changes of this file")
    said = run(capsys, "preview")[1]
    assert "decided in different ways" in said
    apply(capsys)
    assert touched(reviewed) == []


# --- a review Sheet that was tampered with ----------------------------------


def cell(google, column, value, tab="Changes", row=1):
    head = google.grids[google.sheet][tab][0]
    google.grids[google.sheet][tab][row][head.index(column)] = value


@pytest.mark.parametrize("column", ["File", "Now", "Proposed", "Where", "Link", "Places",
                                    "Operation", "Change ID"])  # fmt: skip
def test_a_row_that_was_changed_is_not_used(reviewed, capsys, column):
    reviewed.decide("Approved")
    cell(reviewed, column, "=HYPERLINK(evil)")
    code, said = apply(capsys)
    assert code == 1 and "counts as not decided" in said
    assert outcomes(reviewed).count("applied and verified") == 2


def test_an_approval_cannot_be_moved_to_another_change(reviewed, capsys):
    rows = reviewed.rows()
    reviewed.decide("Approved", Change_ID=rows[0]["Change ID"])
    cell(reviewed, "Change ID", rows[1]["Change ID"], row=1)
    cell(reviewed, "Change ID", rows[0]["Change ID"], row=2)
    apply(capsys)
    assert touched(reviewed) == []


def test_rows_may_be_sorted_but_not_doubled_or_deleted(reviewed, capsys):
    reviewed.decide("Approved")
    grid = reviewed.grids[reviewed.sheet]["Changes"]
    grid[1:] = grid[:0:-1]
    grid.append(["Rejected", *grid[1][1:]])
    first = dict(zip(grid[0], grid[1], strict=True))
    code, said = apply(capsys)
    assert code == 1 and "twice, with different decisions" in said
    done = {r["Change ID"]: r["Outcome"] for r in reviewed.rows()}
    assert done.pop(first["Change ID"]) == "pending"
    assert set(done.values()) == {"applied and verified"}
    del grid[1], grid[-1]
    assert "no longer in the Sheet" in run(capsys, "preview")[1]


def test_a_row_that_the_tool_did_not_write_does_nothing(reviewed, capsys):
    grid = reviewed.grids[reviewed.sheet]["Changes"]
    grid.append(["Approved", *["x"] * 13, "0123456789ab"])
    grid.append(["Approved"])
    said = run(capsys, "preview")[1]
    assert "is no change of this review" in said and "a row without an ID" in said
    apply(capsys)
    assert touched(reviewed) == []


def test_a_group_row_that_was_changed_decides_nothing(reviewed, capsys):
    reviewed.decide("Approved", "Groups")
    cell(reviewed, "Changes", "999", "Groups", 1)
    cell(reviewed, "Group", "all", "Groups", 2)
    apply(capsys)
    assert touched(reviewed) == []


@pytest.mark.parametrize("tab", ["Changes", "Groups"])
def test_other_columns_stop_the_reading(reviewed, capsys, tab):
    reviewed.decide("Approved")
    reviewed.grids[reviewed.sheet][tab][0][3] = "Something else"
    code, said = run(capsys, "preview")
    assert code == 2 and "columns were changed" in said


# --- files that changed -----------------------------------------------------


def test_a_file_that_changed_after_the_review_is_left_and_proposed_anew(reviewed, capsys):
    reviewed.decide("Approved")
    old = {r["Change ID"] for r in reviewed.rows()}
    reviewed.edit(ODD, lambda d: d.tabs[0][1][""].insert(0, Para.of(("New — start", BODY))))
    code, said = apply(capsys)
    assert code == 1 and "review --renew" in said
    assert touched(reviewed) == []
    assert all(o.startswith("out of date") for o in outcomes(reviewed))
    code, said = run(capsys, "review", "--renew")
    assert code == 0, said
    rows = reviewed.rows()
    new = [r for r in rows if r["Change ID"] not in old]
    assert len(new) == 4 and {r["Decision"] for r in new} == {""}  # asks again
    assert {r["Outcome"].split(":")[0] for r in rows if r not in new} == {
        "replaced by a newer proposal"}  # fmt: skip
    apply(capsys)
    assert touched(reviewed) == []  # the old approvals do not count for the new ones
    for r in new:
        reviewed.decide("Approved", Change_ID=r["Change ID"])
    code, said = apply(capsys)
    assert code == 0, said
    assert reviewed.content[ODD].text.startswith("New - start\nOne 😀 - two - three.\n")


def test_renewing_that_was_interrupted_is_finished(reviewed, capsys):
    reviewed.decide("Approved")
    reviewed.edit(ODD, lambda d: d.tabs[0][1][""].insert(0, Para.of(("New — start", BODY))))
    apply(capsys)
    reviewed.fail["values", reviewed.sheet] = http_error(400)
    assert run(capsys, "review", "--renew")[0] != 0
    reviewed.fail.clear()
    assert len(reviewed.rows()) == 3
    run(capsys, "review", "--renew")
    rows = [r for r in reviewed.rows() if not r["Outcome"].startswith("replaced")]
    assert len(rows) == 4 and {r["Decision"] for r in rows} == {""}


def test_a_change_between_looking_and_writing_is_refused_by_google(reviewed, capsys):
    reviewed.decide("Approved")
    reviewed.before["docs batch", ODD] = lambda: reviewed.edit(
        ODD, lambda d: d.tabs[0][1][""].append(Para.of(("Added", BODY))))  # fmt: skip
    code, _ = apply(capsys)
    assert code == 1 and "—" in reviewed.content[ODD].text
    assert all(o.startswith("out of date") for o in outcomes(reviewed))


def test_a_deleted_file_is_reported(reviewed, capsys):
    reviewed.decide("Approved")
    reviewed.metas[ODD]["trashed"] = True
    code, said = apply(capsys)
    assert code == 1 and "gone or in the trash" in said


def test_new_rules_need_a_new_review(reviewed, home, capsys):
    reviewed.decide("Approved")
    code = code_of(run(capsys, "preview")[1])
    (home / "rules.toml").write_text(RULES.replace("hyphen", "en dash"), "utf-8")
    status, said = run(capsys, "apply", "--confirm", code)
    assert status == 2 and "changed since this review" in said
    assert reviewed.writes == []
    sheet = reviewed.sheet
    assert run(capsys, "review", "--give-up")[0] == 0
    assert reviewed.metas[sheet]["trashed"] and touched(reviewed) == []
    run(capsys, "review", "--all")
    assert "Closed – shut" not in [r["Proposed"] for r in reviewed.rows()]  # no guess


# --- rejections -------------------------------------------------------------


def reject(google, capsys, **where):
    google.decide("Rejected", **where)
    apply(capsys)
    run(capsys, "review", "--give-up")


def test_a_rejection_holds_for_this_change_only(reviewed, capsys):
    reject(reviewed, capsys, Check="font")
    code, said = run(capsys, "review", "--all")
    assert code == 0 and "1 left out" in said
    assert {r["Check"] for r in reviewed.rows()} == {"dash"}  # the others are still proposed


def test_a_rejection_ends_when_its_text_changes(reviewed, capsys):
    reject(reviewed, capsys, Now="Closed—shut")
    run(capsys, "review", "--all")
    assert "Closed—shut" not in [r["Now"] for r in reviewed.rows()]
    run(capsys, "review", "--give-up")

    def rewrite(d):
        d.tabs[0][1][""][2] = Para.of(("Closed—shut for good", BODY))

    reviewed.edit(ODD, rewrite)
    run(capsys, "review", "--all")
    assert "Closed—shut for good" in [r["Now"] for r in reviewed.rows()]


def test_a_rejection_survives_changes_elsewhere_in_the_file(reviewed, capsys):
    reject(reviewed, capsys, Now="Closed—shut")
    reviewed.edit(ODD, lambda d: d.tabs[0][1][""].insert(0, Para.of(("Top", BODY))))
    run(capsys, "review", "--all")
    assert "Closed—shut" not in [r["Now"] for r in reviewed.rows()]


def test_a_rejection_ends_with_another_replacement(reviewed, home, capsys):
    reject(reviewed, capsys, Check="font")
    (home / "rules.toml").write_text(RULES.replace("Georgia", "Lato"), "utf-8")
    run(capsys, "review", ODD)
    assert ("Comic Sans MS", "Lato") in {(r["Now"], r["Proposed"]) for r in reviewed.rows()}


def test_rejections_can_be_seen_and_taken_back(reviewed, capsys):
    reject(reviewed, capsys)
    said = run(capsys, "rejections")[1]
    ids = re.findall(r"^(\w{12}) ", said, re.M)
    assert len(ids) == 3 and "font: Comic Sans MS → Georgia" in said
    assert "nothing to propose" in run(capsys, "review", "--all")[1]
    assert run(capsys, "rejections", "--allow", "nonsense")[0] == 2
    run(capsys, "rejections", "--allow", ids[0])
    run(capsys, "review", "--all")
    assert len(reviewed.rows()) == 1
    run(capsys, "review", "--give-up")
    run(capsys, "rejections", "--allow-all")
    assert "rejected nothing" in run(capsys, "rejections")[1]


def test_a_rejection_can_be_changed_while_the_review_is_open(reviewed, capsys):
    reviewed.decide("Rejected", Check="font")
    apply(capsys)
    reviewed.decide("Approved", Check="font")
    apply(capsys)
    assert "applied and verified" in outcomes(reviewed)
    assert "rejected nothing" in run(capsys, "rejections")[1]


def test_rejections_of_one_account_do_not_count_for_another(reviewed, home, capsys, monkeypatch):
    reject(reviewed, capsys)
    other = Workspace("account-b")
    for fid, meta in reviewed.metas.items():
        if fid.startswith(("document", "folder")):
            other.metas[fid] = dict(meta)
            other.content[fid] = reviewed.content.get(fid)
    sign_in(monkeypatch, home, other)
    run(capsys, "learn")
    run(capsys, "review", "--all")
    assert len(other.rows()) == 3


# --- lost answers, crashes and running twice --------------------------------


@pytest.mark.parametrize("error", [LOST, http_error(500), http_error(503)])
@pytest.mark.parametrize("done", [True, False])
def test_a_lost_answer_never_leads_to_a_second_change(reviewed, capsys, error, done):
    reviewed.decide("Approved")
    reviewed.fail["docs batch", ODD] = [committed(type(error)(*error.args)) if done and
                                        isinstance(error, OSError) else
                                        committed(http_error(error.resp.status)) if done else
                                        error]  # fmt: skip
    code, said = apply(capsys)
    assert code == 0, said
    assert reviewed.content[ODD].text.startswith("One 😀 - two - three.\n")
    assert touched(reviewed) == [("docs batch", ODD)]


def test_a_rate_limit_is_waited_for(reviewed, capsys):
    reviewed.decide("Approved")
    reviewed.fail["docs batch", ODD] = [http_error(429), http_error(429)]
    assert apply(capsys)[0] == 0


def test_an_answer_that_stays_away_leaves_a_failure_and_no_change(reviewed, capsys):
    reviewed.decide("Approved")
    reviewed.fail["docs batch", ODD] = [http_error(500)] * 3
    code, said = apply(capsys)
    assert code == 1 and "The file is as it was" in said
    assert touched(reviewed) == [] and reviewed.sheet
    run(capsys, "review", "--renew")
    assert set(outcomes(reviewed)) == {"pending"}
    reviewed.decide("Approved")
    assert apply(capsys)[0] == 0


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_crash_around_the_writing_is_found_out_later(reviewed, capsys, monkeypatch, when):
    reviewed.decide("Approved")
    real = writing.edit

    def crash(*args):
        if when == "after":
            real(*args)
        raise KeyboardInterrupt

    monkeypatch.setattr(writing, "edit", crash)
    code = code_of(run(capsys, "preview")[1])
    assert run(capsys, "apply", "--confirm", code)[0] == 130
    monkeypatch.setattr(writing, "edit", real)
    assert "not checked yet" in run(capsys, "review", "--give-up")[1]
    code, said = apply(capsys)
    assert code == 0, said
    assert touched(reviewed) == [("docs batch", ODD)]
    assert "Closed - shut" in reviewed.content[ODD].text


def test_applying_again_changes_nothing(reviewed, capsys):
    reviewed.decide("Approved", Check="font")
    code = code_of(run(capsys, "preview")[1])
    run(capsys, "apply", "--confirm", code)
    assert touched(reviewed) == [("docs batch", ODD)]
    run(capsys, "apply", "--confirm", code)
    apply(capsys)
    assert touched(reviewed) == [("docs batch", ODD)]


def test_two_runs_at_the_same_time(reviewed, home, capsys):
    reviewed.decide("Approved")
    code = code_of(run(capsys, "preview")[1])
    account = ledger_of(home).parent.name
    other = Ledger(ledger_of(home), account)
    with other.working():
        for command in (("apply", "--confirm", code), ("review", "--all"), ("review", "--renew")):
            status, said = run(capsys, *command)
            assert status == 2 and "still running" in said
    other.close()
    assert touched(reviewed) == []
    assert run(capsys, "apply", "--confirm", code)[0] == 0


# --- verification -----------------------------------------------------------


def test_a_result_that_is_not_as_expected_is_a_failure(reviewed, capsys):
    reviewed.decide("Approved")
    batch = reviewed.content[ODD].batch

    def odd(body):  # Google also does something that nobody asked for
        batch(body)
        reviewed.content[ODD].tabs[0][1][""][2].chars[0][1]["bold"] = True

    reviewed.content[ODD].batch = odd
    reviewed.content[ODD].__class__.__deepcopy__ = lambda self, _: self
    try:
        code, said = apply(capsys)
    finally:
        del reviewed.content[ODD].__class__.__deepcopy__
    assert code == 1 and "not exactly as expected" in said and "Version history" in said
    assert reviewed.sheet


def test_text_that_a_comment_is_about_is_left_to_the_person(world, capsys):
    world.notes[ODD] = {"c1": "—"}
    run(capsys, "review", "--all")
    rows = {r["Now"]: r for r in world.rows()}
    assert "comment" in rows["Closed—shut"]["Please note"]
    assert rows["Closed—shut"]["Operation"] == "for you to do by hand"


def test_a_comment_that_got_lost_is_noticed(reviewed, capsys):
    reviewed.notes[ODD] = {"c1": "three"}
    reviewed.decide("Approved")
    batch = reviewed._whole

    def loses(fid, body):
        reviewed.notes.clear()
        return batch(fid, body)

    reviewed._whole = loses
    code, said = apply(capsys)
    assert code == 1 and "comments are not the same" in said


# --- permissions and other people's files -----------------------------------


def test_without_permission_to_write_nothing_happens(reviewed, home, capsys):
    (home / "write-token.json").unlink()
    reviewed.decide("Approved")
    code, said = apply(capsys)
    assert code == 2 and "login CLIENT_FILE --write" in said
    assert reviewed.writes == [] and set(outcomes(reviewed)) == {"pending"}


def test_only_apply_uses_the_permission_to_write(world, home, capsys, monkeypatch):
    asked = []
    real = drive.load_credentials
    monkeypatch.setattr(
        drive,
        "load_credentials",
        lambda path, scopes: (asked.append(path.name), real(path, scopes))[1],
    )
    for command in (["learn", "--refresh"], ["check", "--all"], ["check", "--all", "--sheet"],
                    ["review", "--all"], ["preview"], ["rejections"], ["history"],
                    ["review", "--renew"], ["review", "--give-up"]):  # fmt: skip
        assert run(capsys, *command)[0] == 0
    assert set(asked) == {"token.json"}
    assert touched(world) == []


def test_the_permission_must_be_of_the_same_account(reviewed, home, capsys, monkeypatch):
    reviewed.decide("Approved")
    build = drive.build
    other = Workspace("account-b")
    monkeypatch.setattr(drive, "build", lambda *a, credentials, **k: (
        other.seen_with(credentials.scopes) if credentials.scopes == drive.WRITE_SCOPES
        else build(*a, credentials=credentials, **k)))  # fmt: skip
    code, said = apply(capsys)
    assert code == 2 and "another Google account" in said
    assert touched(reviewed) == [] and touched(other) == []


def test_logout_write_removes_only_the_permission_to_write(world, home, capsys):
    assert run(capsys, "logout-write")[0] == 0
    assert (home / "token.json").exists() and not (home / "write-token.json").exists()
    assert run(capsys, "logout-write")[0] == 0


@pytest.mark.parametrize("change, why", [
    ({"capabilities": {"canEdit": False}}, "does not allow"),
    ({"contentRestrictions": [{"readOnly": True}]}, "locked"),
    ({"ownedByMe": False}, "someone else"),
])  # fmt: skip
def test_files_that_may_not_be_changed(reviewed, capsys, change, why):
    reviewed.decide("Approved")
    reviewed.metas[ODD] |= change
    code, said = apply(capsys)
    assert code == 1 and why in said and touched(reviewed) == []
    reviewed.metas[ODD]["ownedByMe"] = True
    run(capsys, "review", "--give-up")
    if "ownedByMe" not in change:
        run(capsys, "review", "--all")
        assert {r["Operation"] for r in reviewed.rows()} == {"for you to do by hand"}
        assert all(why in r["Please note"] for r in reviewed.rows())


def test_the_person_is_told_when_others_see_the_change(world, capsys):
    world.metas[ODD]["shared"] = True
    run(capsys, "review", "--all")
    assert all("Shared with others" in r["Please note"] for r in world.rows())


# --- the end of the review Sheet --------------------------------------------


def done(google, capsys):
    google.decide("Approved")
    sheet = google.sheet
    return sheet, apply(capsys)


def test_a_sheet_with_a_tab_of_the_person_is_kept(reviewed, capsys):
    reviewed.grids[reviewed.sheet]["My notes"] = [["keep"]]
    reviewed.tabs[reviewed.sheet]["My notes"] = 77
    sheet, (_, said) = done(reviewed, capsys)
    assert "added or removed a tab" in said and not reviewed.metas[sheet].get("trashed")


def test_a_file_that_is_not_the_review_is_never_removed(reviewed, home, capsys):
    db = sqlite3.connect(ledger_of(home))
    reviewed.decide("Approved")
    sheet = reviewed.sheet
    code = code_of(run(capsys, "preview")[1])
    reviewed.metas[sheet]["properties"]["drivenormReport"] = "something else"
    _, said = run(capsys, "apply", "--confirm", code)
    assert "is not the Sheet that this review made" in said
    assert not reviewed.metas[sheet].get("trashed")
    db.close()


def test_a_decision_changed_at_the_last_moment_keeps_the_sheet(reviewed, capsys):
    reviewed.decide("Approved")
    sheet = reviewed.sheet
    reviewed.before["values", sheet] = lambda: reviewed.decide("Later", Check="font")
    code, said = apply(capsys)
    assert code == 1 and "changed a decision in the meantime" in said
    assert not reviewed.metas[sheet].get("trashed")


def test_removing_the_sheet_is_finished_after_an_interruption(reviewed, capsys):
    reviewed.decide("Approved")
    sheet = reviewed.sheet
    reviewed.fail["update", sheet] = [http_error(500)] * 5
    assert apply(capsys)[0] != 0
    assert not reviewed.metas[sheet].get("trashed")
    assert "to remove the Sheet" in run(capsys, "preview")[1]
    code, _ = run(capsys, "apply")
    assert code == 0 and reviewed.metas[sheet]["trashed"]
    assert touched(reviewed) == [("docs batch", ODD)]


def test_a_sheet_that_the_person_deleted(reviewed, capsys):
    reviewed.metas[reviewed.sheet]["trashed"] = True
    assert run(capsys, "review", "--give-up")[0] == 0
    assert run(capsys, "preview")[0] == 2
    assert run(capsys, "review", "--all")[0] == 0


@pytest.mark.parametrize("call, error", [
    ("create", committed(ConnectionResetError())), ("create", ConnectionResetError()),
    ("values", http_error(400)), ("batch", http_error(400)), ("update", http_error(400)),
])  # fmt: skip
def test_making_the_sheet_is_finished_after_an_interruption(world, capsys, call, error):
    world.fail[call, "*"] = [error]
    run(capsys, "review", "--all")
    if [m for m in world.made if m["name"].startswith("Review")] == []:
        assert run(capsys, "preview")[0] == 2
        assert run(capsys, "review", "--all")[0] == 0
    assert len(world.made) == 1 and len(world.rows()) == 3
    world.decide("Approved")
    assert apply(capsys)[0] == 0


def test_the_review_sheet_is_not_reviewed_itself(reviewed, capsys):
    said = run(capsys, "check", "--all")[1]
    assert "15 files checked" in said


def test_a_second_review_waits_for_the_first(reviewed, capsys):
    code, said = run(capsys, "review", "--all")
    assert code == 2 and "A review is open" in said


# --- what the person did -----------------------------------------------------


def test_done_by_hand_is_checked(reviewed, capsys):
    reviewed.decide("Done by hand", Check="font")
    reviewed.decide("Rejected", Check="dash")
    code, said = apply(capsys)
    assert code == 1 and "still in the file: Comic Sans MS" in said

    def put_right(d):
        for p in d.tabs[0][1][""]:
            for char in p.chars:
                char[1]["weightedFontFamily"] = BODY["weightedFontFamily"]

    reviewed.edit(ODD, put_right)
    code, said = apply(capsys)
    assert code == 0, said
    assert touched(reviewed) == []


def test_what_to_review_has_to_be_said(world, capsys):
    assert run(capsys, "review")[0] == 2
    assert run(capsys, "preview")[0] == 2
    assert run(capsys, "review", "--folder", "Nowhere")[0] == 2
    assert run(capsys, "review", "--folder", "Notes")[0] == 0


def test_a_damaged_ledger_changes_nothing(reviewed, home, capsys):
    reviewed.decide("Approved")
    code = code_of(run(capsys, "preview")[1])
    db = sqlite3.connect(ledger_of(home))
    db.execute("UPDATE items SET proposal = '{}'")
    db.commit()
    db.close()
    status, said = run(capsys, "apply", "--confirm", code)
    assert status == 2 and "damaged" in said and touched(reviewed) == []


@pytest.mark.parametrize("damage, why", [
    (lambda path: path.write_bytes(b"no database" * 99), "do not delete it"),
    (lambda path: sql(path, "PRAGMA user_version = 99"), "another version"),
    (lambda path: sql(path, "UPDATE info SET value = 'x' WHERE key = 'account'"), "another Google"),
])  # fmt: skip
def test_decisions_that_cannot_be_trusted_are_not_used(reviewed, home, capsys, damage, why):
    reviewed.decide("Approved")
    damage(ledger_of(home))
    status, said = run(capsys, "preview")
    assert status == 2 and why in said and touched(reviewed) == []


def sql(path, statement):
    db = sqlite3.connect(path)
    db.execute(statement)
    db.commit()
    db.close()
