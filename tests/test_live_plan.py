"""A rehearsal of docs/live-test.md in the simulated Google. It shows that the plan and its
script work, and nothing about the real Google."""

from __future__ import annotations

import json

import pytest

from scripts import draw_review, live_test
from tests.support import run
from tests.test_normalize import apply
from tests.workspace import Workspace, sign_in


@pytest.fixture
def account(tmp_path, monkeypatch):
    google = Workspace()
    sign_in(monkeypatch, tmp_path / "home", google)
    (tmp_path / "home" / "rules.toml").write_text(live_test.RULES.read_text("utf-8"), "utf-8")
    return google


def snap(tmp_path, name):
    path = tmp_path / name
    live_test.main(["snapshot", str(path)])
    return json.loads(path.read_text("utf-8"))


def test_the_plan_can_be_carried_out(account, tmp_path, capsys):
    live_test.main(["make"])
    code, said = run(capsys, "learn")
    assert code == 0, said
    before = snap(tmp_path, "before.json")
    assert run(capsys, "review", "--all")[0] == 0
    assert live_test.compare(before, snap(tmp_path, "review.json")) == [
        "Review of changes" + line.partition("Review of changes")[2]
        for line in live_test.compare(before, snap(tmp_path, "again.json"))]  # fmt: skip
    account.decide("Approve", File="Trip Report #1", Where="paragraph 1, place 1 of 2")
    account.decide("Reject", File="Trip Report #1", Where="paragraph 1, place 2 of 2")
    assert account.decide("Reject", File="Trip Report #1", Check="font") == 1
    account.decide("Approve remaining", "FILES", File="Trip Report #2")
    account.decide("Reject remaining", "FILES", File="Trip Report #3")
    for name in ("Trip Report (4)", "Packing List #1", "Slides #1", "Word File #1.docx"):
        assert account.decide("Approve", File=name), name
    apply(capsys)
    assert len([r for r in account.rows() if not r["Proposed fix"].startswith("[")]) == 3
    after = snap(tmp_path, "after.json")
    said = live_test.compare(before, after)
    by_name = {line.partition(":")[0]: line for line in said
               if "Review of" not in line and line[0] != " "}  # fmt: skip
    assert set(by_name) == {"Trip Report #1", "Trip Report #2", "Trip Report (4)",
                            "Packing List #1", "Slides #1", "Word File #1", "Word File #1.docx"
                            }  # fmt: skip
    assert "in the trash" in by_name["Word File #1.docx"] and ": new" in by_name["Word File #1"]
    assert by_name["Trip Report (4)"].endswith(": name changed")
    assert "    + paragraph 1: The trail is closed - take the bridge — or wait." in said
    assert sum(line.startswith("    +") for line in said) == 4  # nothing else has another text
    account.decide("Reject", File="Lookup #1")
    account.decide("Reject", File="Word File #2.docx")
    sheet = account.sheet
    assert apply(capsys)[0] == 0
    assert account.metas[sheet]["trashed"]
    # A file of a kind that is not looked at does not stop the script.
    account.metas["shortcut-1"] = {"id": "shortcut-1", "name": "Short", "ownedByMe": True,
                                   "mimeType": "application/vnd.google-apps.shortcut"}  # fmt: skip
    assert "shortcut-1" in snap(tmp_path, "end.json")


def test_the_script_refuses_a_drive_that_is_used(account, tmp_path, monkeypatch):
    account.add("document-of-somebody", "Diary", live_test_doc(), "root")
    with pytest.raises(SystemExit, match="did not make"):
        live_test.main(["make"])
    assert account.writes == []
    monkeypatch.delenv("DRIVENORM_HOME")
    with pytest.raises(SystemExit, match="DRIVENORM_HOME"):
        live_test.main(["make"])


def live_test_doc():
    from tests.workspace import Para, SimDoc

    return SimDoc(Para.of(("private", {})))


def test_the_picture_of_the_sheet_is_what_the_program_makes():
    assert draw_review.draw() == draw_review.OUT.read_text("utf-8"), (
        "run: python scripts/draw_review.py"
    )
