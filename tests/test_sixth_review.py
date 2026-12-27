"""Defects that reviews of 0.5.0 found before it was released."""

from __future__ import annotations

import re
from contextlib import closing

import pytest

from drivenorm import drive
from drivenorm.normalize import review
from drivenorm.normalize.ledger import Ledger
from drivenorm.wishes import understand
from tests import test_normalize
from tests.support import run
from tests.test_normalize import BODY, ODD, apply, code_of, ledger_of
from tests.workspace import Para, SimDoc

home, world, reviewed = test_normalize.home, test_normalize.world, test_normalize.reviewed

# --- the review Sheet -------------------------------------------------------


def grid(google, tab="FINDINGS"):
    return google.grids[google.sheet][tab]


def approved(said):
    """How many changes the preview would make."""
    return int(re.search(r"(\d+) approved", said)[1]) if "approved" in said else 0


def test_the_program_never_writes_a_decision(reviewed, capsys):
    """The rows can be sorted between looking them up and writing."""
    google, sheet = reviewed, reviewed.sheet
    google.decide("Approve remaining", "FILES")
    for row in grid(google)[2:]:
        row[5] = "Manual review"
    code = code_of(run(capsys, "preview")[1])
    mine = {r[-1]: r[5] for r in grid(google)[1:]}
    google.before["batch", sheet] = lambda: grid(google).__setitem__(
        slice(1, None), grid(google)[:0:-1])  # fmt: skip
    run(capsys, "apply", "--confirm", code)
    assert {r[-1]: r[5] for r in grid(google)[1:]} == mine
    # And every text is back in its own row.
    said = run(capsys, "preview")[1]
    assert "in another column" not in said
    assert [r["ID"] for r in google.rows() if r["Proposed fix"].startswith("[Applied")] == [
        next(i for i, d in mine.items() if d == "Pending")]  # fmt: skip


def test_a_text_in_the_wrong_row_is_put_right_by_the_next_run(reviewed, capsys):
    google, sheet = reviewed, reviewed.sheet
    first = grid(google)[1][-1]
    grid(google)[1][5] = "Approve"
    code = code_of(run(capsys, "preview")[1])
    google.before["batch", sheet] = lambda: grid(google).__setitem__(
        slice(1, None), grid(google)[:0:-1])  # fmt: skip
    real = google._batch

    def stops(spreadsheetId, body):
        request = real(spreadsheetId, body)
        done = request.execute

        def execute(**how):
            done(**how)
            raise KeyboardInterrupt

        request.execute = execute
        return request

    google._batch = stops
    run(capsys, "apply", "--confirm", code)
    google._batch = real
    apply(capsys)
    assert "in another column" not in run(capsys, "preview")[1]
    assert [r["ID"] for r in google.rows() if "[Applied" in r["Proposed fix"]] == [first]


def test_a_changed_text_is_never_put_right_and_then_used(reviewed, capsys):
    google = reviewed
    first, second = grid(google)[1], grid(google)[2]
    first[4], first[5] = first[4].replace("After: ", "After: my own "), "Approve"
    second[5] = "Approve"
    apply(capsys)
    assert "my own" in grid(google)[1][4]
    said = run(capsys, "preview")[1]
    assert "was changed in another column" in said
    row = next(r for r in google.rows() if r["ID"] == first[-1])
    assert "verified" not in row["Outcome"]
    assert "Nothing" in said or approved(said) == 0, said


@pytest.mark.parametrize("empty", ["", "Pending"])
def test_a_rejection_of_the_file_is_not_turned_into_an_approval(reviewed, capsys, empty):
    google = reviewed
    google.decide("Reject remaining", "FILES")
    grid(google)[1][5], grid(google)[2][5] = "Manual review", empty
    apply(capsys)
    google.decide("Approve remaining", "FILES")
    assert approved(run(capsys, "preview")[1]) == 0
    grid(google)[2][5] = "Approve"  # but its own row can take the rejection back
    assert approved(run(capsys, "preview")[1]) == 1


def test_files_that_look_the_same_are_told_apart(world, capsys):
    for letter in "ab":
        world.add(f"twin-{letter * 16}", "Twin", SimDoc(Para.of((f"{letter} — b", BODY))),
                  "folder-Notes")  # fmt: skip
    run(capsys, "review", "--all")
    twins = [r for r in grid(world, "FILES") if str(r[0]).startswith("Twin")]
    assert [r[0] for r in twins] == ["Twin (in Notes, file 1)", "Twin (in Notes, file 2)"]
    twins[0][3] = "Approve remaining"
    twins[0][4], twins[1][4] = twins[1][4], twins[0][4]
    said = run(capsys, "preview")[1]
    assert said.count("was changed in another column") == 2 and approved(said) == 0


@pytest.mark.parametrize("first", ["Approve", "Reject"])
def test_the_row_of_what_is_done_may_be_deleted(reviewed, capsys, first):
    google, sheet = reviewed, reviewed.sheet
    grid(google)[1][5] = first
    apply(capsys)
    del grid(google)[1]
    assert "no longer in the Sheet" not in run(capsys, "preview")[1]
    for row in grid(google)[1:]:
        row[5] = "Reject"
    apply(capsys)
    assert google.metas[sheet].get("trashed")


def test_new_rows_get_their_choices_after_any_interruption(reviewed, capsys):
    google, sheet = reviewed, reviewed.sheet
    google.decide("Approve")
    code = code_of(run(capsys, "preview")[1])
    google.edit(ODD, lambda d: d.tabs[0][1][""].insert(0, Para.of(("New — start", BODY))))
    run(capsys, "apply", "--confirm", code)
    real = google._batch

    def stops(spreadsheetId, body):
        if any("dataValidation" in q.get("updateCells", {}).get("fields", "")
               for q in body["requests"]):  # fmt: skip
            raise KeyboardInterrupt
        return real(spreadsheetId, body)

    google._batch = stops
    assert run(capsys, "review", "--renew")[0] != 0
    google._batch = real
    google.batches.clear()
    code, said = run(capsys, "review", "--renew")
    assert code == 0, said
    tab = google.tabs[sheet]["FINDINGS"]
    dressed = {q["updateCells"]["start"]["rowIndex"] for b in google.batches for q in b["requests"]
               if "dataValidation" in q.get("updateCells", {}).get("fields", "")
               and q["updateCells"]["start"]["sheetId"] == tab}  # fmt: skip
    assert dressed == set(range(1, len(grid(google))))
    assert any("setBasicFilter" in q for b in google.batches for q in b["requests"])


def test_the_counts_are_numbers(reviewed):
    assert all(isinstance(v, int) for r in grid(reviewed, "FILES")[1:] for v in r[1:3])


def ledger_items(home):
    path = ledger_of(home)
    ledger = Ledger(path, path.parent.name)
    with closing(ledger.db):
        return ledger.items(ledger.review().id)


def test_links_follow_their_rows_when_someone_sorts(world, home, capsys):
    world.add("zeta-aaaaaaaaaaaaaaaa", "Zeta", SimDoc(Para.of(("A — b", BODY))), "folder-Notes")
    run(capsys, "review", "--all")
    items = ledger_items(home)
    sheet, tab = world.sheet, world.tabs[world.sheet]["FINDINGS"]
    world.batches.clear()
    world.before["batch", sheet] = lambda: grid(world).__setitem__(
        slice(1, None), grid(world)[:0:-1])  # fmt: skip
    review._dress(drive.Drive.connect(home / "token.json", 5000), sheet, items)
    links = {}
    for q in (q["updateCells"] for b in world.batches for q in b["requests"] if "updateCells" in q):
        if q["start"]["sheetId"] == tab:
            cell = q["rows"][0]["values"][0]
            links[q["start"]["rowIndex"]] = cell["userEnteredFormat"]["textFormat"]["link"]["uri"]
    for n, row in enumerate(grid(world)[1:], 1):
        assert ("zeta" in links[n]) == (row[0] == "Zeta")


@pytest.mark.parametrize("line", [
    'Replace "#1" with "No. 1" in names', 'Replace "#1" with "#01" in names',
    'Replace "#1" with "1" in names',
])  # fmt: skip
def test_a_way_to_number_that_is_not_known_is_not_guessed_at(line):
    assert understand(line).unknown == [line]


# --- names ------------------------------------------------------------------


@pytest.mark.parametrize("line, bad, good", [
    ('Replace "#1" with "- 1" in names', {"Series #1", "Series#1"}, "- 1"),
    ('Replace "#" with "- #" in titles', {"Series #1", "Series#1"}, "- 1"),
    ('Replace "Title#1" with "Title #1" in file names', {"Series#1"}, "#1"),
    ('Replace " - #1" with " #1" in file names', {"Series - #1", "Series - 1"}, "#1"),
    ('Replace "#1" with "- #1" in names', {"Series #1", "Series#1"}, "- #1"),
    ('Replace "#1" with "(1)" in names', {"Series #1", "Series#1"}, "(1)"),
    ('Replace "Title #1" with "Title#1" in names', {"Series #1"}, "#1 without a space"),
])  # fmt: skip
def test_a_line_about_numbers_is_not_about_plain_numbers(line, bad, good):
    from drivenorm.baseline import Baseline
    from drivenorm.compare import judge
    from drivenorm.facts import FileFacts
    from drivenorm.text import scan_name

    rules = understand(line).rules
    found = {}
    for name in ("Series #1", "Series#1", "Series - #1", "Series - 1", "Boeing 737",
                 "Quiz: Part 1", "Budget 2025"):  # fmt: skip
        facts = FileFacts("x", name, "doc", "Google Doc", path=name)
        scan_name(facts)
        for f in judge(facts, Baseline(rules, [])).findings:
            found[name] = f.wanted
    assert found == dict.fromkeys(bad, (good,))


@pytest.mark.parametrize("name, seen", [
    ("Q#1", True), ("Trip 2024#3", True), ("Unit A#2", True), ("Notes on C#7", False),
])  # fmt: skip
def test_a_number_without_a_space_after_a_letter_or_a_digit(name, seen):
    from drivenorm.facts import FileFacts
    from drivenorm.text import GLUED, scan_name

    facts = FileFacts("x", name, "doc", "Google Doc", path=name)
    scan_name(facts)
    assert (GLUED in facts.counts.get("name numbering", {})) is seen
