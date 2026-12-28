"""Files that move, and folders that get another name, after the baseline was recorded. What was
learned from a file stays. Which folder it speaks for is where it is now. Version 0.6.0 went by
where it had been, and said "in this folder" of files that were not in it any more."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest
from google.auth.exceptions import RefreshError

from drivenorm.baseline import Baseline
from drivenorm.compare import judge
from drivenorm.drive import Drive, DriveError
from drivenorm.facts import FileFacts, Place
from drivenorm.readers.local import Unreadable
from drivenorm.report import describe_baseline
from drivenorm.rules import Exemption, Rules
from drivenorm.store import Store
from tests import test_files
from tests.support import SHEET, http_error, run
from tests.test_fifth_audit import stop_at, texts, theirs
from tests.test_fourth_review import DOC_ID
from tests.test_normalize import apply, code_of, outcomes, touched
from tests.test_scope import saved
from tests.workspace import Cell, Para, SimBook, SimDoc, look

home, world = test_files.home, test_files.world

# --- how files are counted ----------------------------------------------------


def doc(n, folder, name="", kind="doc", **counts):
    name = name or f"N{n}"
    fmt = "Google Doc" if kind == "doc" else "Google Sheet"
    path = f"{folder}/{name}" if folder else name
    ids = [f"id of {folder}", "root"] if folder else ["root"]
    facts = FileFacts(f"file {n}", name, kind, fmt, path=path, folder_ids=ids)
    for feature, value in counts.items():
        facts.add(feature.replace("_", " "), value)
    return facts


def moved(files, folder, fid=""):
    """The places of these files after they were put in another folder."""
    ids = [fid or f"id of {folder}", "root"] if folder else ["root"]
    return {f.file_id: Place(f"{folder}/{f.name}".strip("/"), ids, f.name) for f in files}


# Enough of the rest of the Drive to have a habit of its own.
REST = [doc(100 + n, f"Folder {n}", dash="hyphen") for n in range(30)]
FIVE = [doc(n, "A", dash="en dash") for n in range(5)]
IN_A, IN_B = doc(50, "A", dash="em dash"), doc(51, "B", dash="em dash")


def evidence(facts, files, places=None, rules=None):
    return [f.evidence for f in judge(facts, Baseline(rules or Rules(), files, places)).findings]


NEAR = "5 of the 5 other Google Docs in this folder mainly use en dash; none use em dash"
WIDE = "30 of 35 comparable Google Docs (86%) mainly use hyphen; none use em dash"


def test_a_file_is_compared_with_those_that_are_in_its_folder_now():
    """The defect that was reported: five documents were learned in A and are in B now."""
    files = REST + FIVE
    assert evidence(IN_A, files) == [NEAR] and evidence(IN_B, files) == [WIDE]
    now = moved(FIVE, "B")
    assert evidence(IN_A, files, now) == [WIDE] and evidence(IN_B, files, now) == [NEAR]


def test_what_was_learned_from_them_stays():
    before, after = Baseline(Rules(), FIVE), Baseline(Rules(), FIVE, moved(FIVE, "B"))
    assert before.formats == after.formats
    for group in ("doc", "any"):
        assert before.most(group, "dash") == after.most(group, "dash")
    assert [f.folder for f in FIVE] == ["A"] * 5  # and the facts themselves are not changed


def test_a_plain_pair_of_path_and_folders_is_enough():
    now = {f.file_id: (f"B/{f.name}", ["id of B", "root"]) for f in FIVE}
    assert evidence(IN_A, REST + FIVE, now) == [WIDE]


@pytest.mark.parametrize(("gone", "near"), [(1, False), (0, True)])
def test_a_habit_needs_enough_files_that_are_still_there(gone, near):
    said = evidence(IN_A, REST + FIVE, moved(FIVE[:gone], "B"))
    assert (said == [NEAR]) == near


def test_half_of_a_folder_is_counted_by_who_is_in_it_now():
    """Two others in the folder do the same, so it is no exception, until they leave."""
    same = [doc(60 + n, "A", dash="em dash") for n in range(2)]
    others = [doc(70 + n, "A", dash="hyphen") for n in range(2)]
    files = REST + same + others
    assert evidence(IN_A, files) == []
    assert len(evidence(IN_A, files, moved(same, "B"))) == 1
    assert evidence(IN_B, files, moved(same, "B")) == []


@pytest.mark.parametrize("where", ["A", "B"])
def test_a_file_is_never_its_own_evidence_wherever_it_went(where):
    """It is taken out of the folder that it is counted in, and put back there."""
    files = REST + FIVE
    now = moved(FIVE, "B")
    baseline = Baseline(Rules(), files, now)
    counted = {k: dict(+v) for k, v in baseline.main_value.items() if +v}
    itself = FIVE[0].at(now[FIVE[0].file_id]) if where == "B" else FIVE[0]
    with baseline.without(itself.file_id):
        assert baseline.most("doc/id of B", "dash").total == 4
        assert baseline.most("doc/id of A", "dash").total == 0
        assert all(n >= 0 for v in baseline.main_value.values() for n in v.values())
        assert baseline.folders["id of B"] == 4 and baseline.folders["id of A"] == 0
    assert counted == {k: dict(+v) for k, v in baseline.main_value.items() if +v}


def test_name_styles_and_the_home_of_a_category_go_with_the_files():
    bills = [doc(n, "A", f"Bill: {n}", name_style="Title Case") for n in range(5)]
    before, after = Baseline(Rules(), bills), Baseline(Rules(), bills, moved(bills, "B"))
    assert before.folder_norm("id of A") and not before.folder_norm("id of B")
    assert after.folder_norm("id of B") and not after.folder_norm("id of A")
    assert before.home_of("Bill").value == "id of A" and after.home_of("Bill").value == "id of B"
    [found] = judge(doc(50, "A", "Bill: 50"), after).findings
    assert found.wanted == ("id of B",)
    assert found.evidence == "5 of your 5 other 'Bill: …' files are in B"
    said = describe_baseline(after)
    assert "B: 5 of 5 files named" in said and "'Bill: …' files: 5 of 5 in B" in said
    assert "A: " not in said


def test_files_that_went_to_the_top_are_loose():
    files = [doc(n, f"Folder {n}") for n in range(12)]
    assert Baseline(Rules(), files).loose == 0
    assert Baseline(Rules(), files, moved(files[:3], "")).loose == 3


# --- folders with another name -------------------------------------------------


def test_a_folder_with_another_name_is_the_same_folder():
    now = moved(FIVE, "Archive/A 2026", "id of A")
    assert evidence(IN_A, REST + FIVE, now) == [NEAR]
    bills = [doc(n, "A", f"Bill: {n}") for n in range(5)]
    baseline = Baseline(Rules(), bills, moved(bills, "A 2026", "id of A"))
    [found] = judge(doc(50, "Folder 1", "Bill: 50"), baseline).findings
    assert found.wanted == ("id of A",) and found.evidence.endswith("files are in A 2026")


def test_another_folder_that_took_over_the_name_is_another_folder():
    files = REST + FIVE
    new = doc(52, "A", dash="em dash")
    new.folder_ids = ["id of the new A", "root"]
    assert evidence(new, files, moved(FIVE, "Old A", "id of A")) == [WIDE]


@pytest.mark.parametrize("name", ["Plan", "Plan/B", "N0"])
def test_a_file_with_another_name_does_not_hide_its_folder(name):
    """The name is learned, the folder is not, and a name can have a slash in it."""
    now = {"file 0": Place(f"B/C/{name}", ["id of C", "id of B", "root"], name)}
    baseline = Baseline(Rules(), [FIVE[0]], now)
    assert baseline.names == {"id of C": "B/C"}
    assert baseline.files["file 0"].name == "N0"


# --- exemptions ------------------------------------------------------------------


@pytest.mark.parametrize("path", ["Old/*", "id:id of Old"])
def test_exempt_is_what_is_in_an_exempt_folder_now(path):
    rules, files = Rules(exemptions=[Exemption(path)]), REST + FIVE
    into = Baseline(rules, files, moved(FIVE, "Old"))
    assert len(into) == 30 and "id of A" not in into.folders and "id of Old" not in into.folders
    old = [doc(n, "Old", dash="en dash") for n in range(5)]
    assert len(Baseline(rules, REST + old)) == 30
    out = Baseline(rules, REST + old, moved(old, "A"))
    assert len(out) == 35 and out.folders["id of A"] == 5
    assert evidence(IN_A, REST + old, moved(old, "A"), rules) == [NEAR]


def test_an_exemption_of_one_check_goes_by_the_folder_of_today():
    rules, files = Rules(exemptions=[Exemption("Old/*", ("dash",))]), REST + FIVE
    baseline = Baseline(rules, files, moved(FIVE, "Old"))
    assert baseline.folders["id of Old"] == 5 and baseline.most("doc", "dash").total == 30
    with baseline.without("file 0"):
        assert baseline.folders["id of Old"] == 4 and baseline.most("doc", "dash").total == 30


def test_a_folder_whose_new_name_is_exempt():
    rules = Rules(exemptions=[Exemption("Old/*")])
    assert len(Baseline(rules, FIVE, moved(FIVE, "Old", "id of A"))) == 0


# --- the same in a whole run --------------------------------------------------------

TWELVE = [f"document-number-{n:03}" for n in range(12)]
TOUR = [f"document-of-tour-{n}" for n in range(6)]
FONT = "in this folder mainly use Lora; none use Papyrus"
MOVED = "in another folder"


def text(font):
    return SimDoc(Para.of(("Some words.", look(font, 11))))


@pytest.fixture
def tour(world, home, capsys):
    """Twelve documents in Notes with one font, and six in Tour with another one."""
    world.folder("Tour")
    world.folder("Menu")
    for n, fid in enumerate(TOUR):
        world.add(fid, f"Stop #{n}", text("Lora"), "folder-Tour")
    world.add(DOC_ID, "Stop #50", text("Papyrus"), "folder-Tour")
    assert run(capsys, "learn")[0] == 0
    return world


def put_in(world, fids, folder):
    for fid in fids:
        world.metas[fid]["parents"] = [folder]


def found_in(capsys, tmp_path, *what):
    out = tmp_path / f"{len(list(tmp_path.iterdir()))}.json"
    code, said = run(capsys, "check", *what, "--json", out)
    assert code == 0, said
    return [f["evidence"] for f in json.loads(out.read_text("utf-8"))["findings"]
            if f["file_id"] == DOC_ID and f["feature"] == "font"]  # fmt: skip


@pytest.mark.parametrize("what", [DOC_ID, "--all"])
def test_each_check_goes_by_where_the_files_are(tour, home, capsys, tmp_path, what):
    """A check of one link reads no other file. It lists the Drive, which is enough."""
    facts = saved(home)
    assert found_in(capsys, tmp_path, what) == [f"6 of the 6 other Google Docs {FONT}"]
    put_in(tour, TOUR[:1], "folder-Menu")
    assert found_in(capsys, tmp_path, what) == [f"5 of the 5 other Google Docs {FONT}"]
    put_in(tour, TOUR, "folder-Menu")
    assert not any(FONT in e for e in found_in(capsys, tmp_path, what))
    put_in(tour, [DOC_ID], "folder-Menu")
    assert found_in(capsys, tmp_path, what) == [f"6 of the 6 other Google Docs {FONT}"]
    assert saved(home) == facts  # nothing was learned anew, and the baseline has the same ID


def test_a_file_that_the_list_forgot_is_where_google_says(
    tour, home, capsys, tmp_path, monkeypatch
):
    put_in(tour, TOUR[:2], "folder-Menu")
    hide(tour, monkeypatch, *TOUR[:2])
    assert not any(FONT in e for e in found_in(capsys, tmp_path, DOC_ID))  # four are left
    assert saved(home)[0]["files"] == 19  # but it counts


def test_files_that_leave_the_scope_and_files_that_move(tour, home, capsys, tmp_path):
    """One is given away and one moves: the first counts nowhere, the second elsewhere."""
    tour.add("document-of-tour-6", "Stop #6", text("Lora"), "folder-Tour")
    run(capsys, "learn", "--refresh")
    tour.metas[TOUR[0]]["parents"] = [theirs(tour)]
    put_in(tour, TOUR[1:2], "folder-Menu")
    assert found_in(capsys, tmp_path, DOC_ID) == [f"5 of the 5 other Google Docs {FONT}"]
    info, facts = saved(home)
    assert info["left_out"] == 1 and TOUR[0] not in facts and TOUR[1] in facts


def test_the_baseline_is_described_with_the_names_of_today(tour, capsys):
    before = run(capsys, "baseline")[1]
    tour.metas["folder-Tour"]["name"] = "Journey"
    after = run(capsys, "baseline")[1]
    assert "Tour: " in before and "Journey: " in after and "Tour: " not in after


# --- approvals ------------------------------------------------------------------------


@pytest.fixture
def approved(tour, capsys):
    """Approved: the font of the folder instead of one that nobody else uses there."""
    assert run(capsys, "review", DOC_ID)[0] == 0
    assert [(r["Check"], r["Proposed"], r["Judged by"]) for r in tour.rows()] == [
        ("font", "Lora", "baseline")
    ]
    tour.decide("Approve")
    tour.writes.clear()
    return tour


def fonts(world):
    return json.dumps(world.content[DOC_ID].json())


def test_an_approval_is_not_carried_out_when_its_evidence_moved_away(approved, capsys):
    put_in(approved, TOUR, "folder-Menu")
    code, said = run(capsys, "preview")
    assert code == 0 and "rested on files" in said and "Lora" not in said
    code, _ = run(capsys, "apply", "--confirm", code_of(said))
    assert code == 1 and touched(approved) == [] and "Papyrus" in fonts(approved)
    assert outcomes(approved)[0].startswith("out of date")
    assert run(capsys, "review", "--renew")[0] == 0
    assert outcomes(approved)[0].startswith("replaced")


def test_evidence_that_moves_after_the_preview_stops_the_run(approved, capsys):
    code = code_of(run(capsys, "preview")[1])
    put_in(approved, TOUR, "folder-Menu")
    done, said = run(capsys, "apply", "--confirm", code)
    assert done == 2 and "preview" in said and touched(approved) == []


def test_an_approval_that_still_follows_is_carried_out(approved, capsys):
    """One of six moves, and a folder gets another name. The habit is the same."""
    put_in(approved, TOUR[:1], "folder-Menu")
    approved.metas["folder-Tour"]["name"] = "Journey"
    code, said = apply(capsys)
    assert code == 0, said
    assert "Papyrus" not in fonts(approved) and "Lora" in fonts(approved)


def test_an_approval_from_while_the_files_were_elsewhere(world, home, capsys):
    """They were in Menu when it was proposed, and are back where they were learned. That
    nothing seems to have moved since then does not mean that the evidence still holds."""
    world.folder("Tour")
    world.folder("Menu")
    for n, fid in enumerate(TOUR):
        world.add(fid, f"Stop #{n}", text("Lora"), "folder-Tour")
    assert run(capsys, "learn")[0] == 0
    world.add(DOC_ID, "Stop #50", text("Papyrus"), "folder-Menu")  # no part of the baseline
    put_in(world, TOUR, "folder-Menu")
    run(capsys, "review", DOC_ID)
    assert [r["Proposed"] for r in world.rows()] == ["Lora"]
    world.decide("Approve")
    world.writes.clear()
    put_in(world, TOUR, "folder-Tour")
    code, _ = apply(capsys)
    assert code == 1 and touched(world) == [] and outcomes(world)[0].startswith("out of date")


def test_a_file_that_moved_itself_is_said_in_the_preview(approved, capsys):
    put_in(approved, [DOC_ID], "folder-Notes")
    code, said = run(capsys, "preview")
    assert code == 0 and MOVED in said and "would make" not in said
    assert run(capsys, "apply", "--confirm", code_of(said))[0] == 1
    assert touched(approved) == [] and MOVED in outcomes(approved)[0]


def test_a_folder_that_became_exempt_by_its_new_name(world, home, capsys):
    """The file is in the same folder. The rules say something else about it by now."""
    world.folder("Tour")
    (home / "rules.toml").write_text(
        '[[rule]]\nfeature = "dash"\nallowed = ["hyphen"]\n\n[[exempt]]\npath = "Old/*"\n', "utf-8"
    )
    assert run(capsys, "learn")[0] == 0
    world.add(DOC_ID, "Stop #50", texts("a — b"), "folder-Tour")  # no part of the baseline
    assert run(capsys, "review", DOC_ID, "--rules-only")[0] == 0
    world.decide("Approve")
    world.writes.clear()
    world.metas["folder-Tour"]["name"] = "Old"
    code, _ = apply(capsys)
    assert code == 1 and touched(world) == [] and outcomes(world)[0].startswith("out of date")


DASH = '[[rule]]\nfeature = "dash"\nallowed = ["hyphen"]\n\n[[exempt]]\npath = "{}"\n'


def hide(world, monkeypatch, *fids):
    """Google's list leaves these out, although they are there."""
    real = world._list

    def listed(q="", **more):
        request = real(q, **more)
        go = request.answer

        def answer():
            page = go()
            page["files"] = [f for f in page["files"] if f["id"] not in fids]
            return page

        request.answer = answer
        return request

    monkeypatch.setattr(world, "_list", listed)


@pytest.mark.parametrize("how", ["another parent", "empty baseline", "not in the list", "name"])
def test_an_exempt_file_is_not_changed_however_it_became_exempt(
    world, home, capsys, monkeypatch, how
):
    if how == "empty baseline":
        for fid in TWELVE:
            del world.metas[fid]
    for n in (1, 2):
        world.metas[f"folder-P{n}"] = world.metas["folder-Notes"] | {
            "id": f"folder-P{n}", "name": "P"}  # fmt: skip
    world.folder("Tour", "folder-P1")
    exempt = {"another parent": "id:folder-P2", "name": "P/Tour/Old*"}.get(how, "P/Old/*")
    (home / "rules.toml").write_text(DASH.format(exempt), "utf-8")
    assert run(capsys, "learn")[0] == 0
    world.add(DOC_ID, "Stop #50", texts("a — b"), "folder-Tour")  # no part of the baseline
    assert run(capsys, "review", DOC_ID, "--rules-only")[0] == 0
    world.decide("Approve")
    world.writes.clear()
    if how == "another parent":  # the path and the nearest folder are the same as before
        world.metas["folder-Tour"]["parents"] = ["folder-P2"]
    elif how == "name":
        world.metas[DOC_ID]["name"] = "Old stop"
    else:
        world.metas["folder-Tour"]["name"] = "Old"
    if how == "not in the list":
        hide(world, monkeypatch, DOC_ID)
    code, _ = apply(capsys)
    assert code == 1 and touched(world) == [] and outcomes(world)[0].startswith("out of date")


def test_a_file_that_was_not_read_is_read_again_before_it_is_judged(approved, capsys):
    """A failed reading says nothing about an approval."""
    approved.metas["folder-Tour"]["name"] = "Journey"
    approved.fail["doc", DOC_ID] = [http_error(400)]
    run(capsys, "check", "--all")
    said = run(capsys, "preview")[1]
    assert "make these 1 changes" in said and "Journey/Stop #50" in said
    code, said = apply(capsys)
    assert code == 0 and "Lora" in fonts(approved), said


def test_what_cannot_be_judged_waits_and_stays_approved(approved, capsys):
    approved.metas["folder-Tour"]["name"] = "Journey"
    approved.fail["doc", DOC_ID] = http_error(400)
    run(capsys, "check", "--all")
    said = run(capsys, "preview")[1]
    assert "could not be read" in said and "would make" not in said
    assert run(capsys, "apply", "--confirm", code_of(said))[0] == 1
    assert touched(approved) == [] and outcomes(approved) == ["pending"]
    del approved.fail["doc", DOC_ID]
    code, said = apply(capsys)
    assert code == 0 and "Lora" in fonts(approved), said


def test_a_file_that_google_refuses_for_now_is_no_loss(world, home, capsys, monkeypatch):
    """It is there, but the list left it out and it cannot be looked up in the usual way."""
    (home / "rules.toml").write_text(DASH.format("Old/*"), "utf-8")
    assert run(capsys, "learn")[0] == 0
    world.add(DOC_ID, "Day #50", texts("a — b"), "folder-Notes")  # no part of the baseline
    run(capsys, "review", DOC_ID, "--rules-only")
    world.decide("Approve")
    hide(world, monkeypatch, DOC_ID)

    def refuse(self, target):
        raise DriveError("not now")

    with monkeypatch.context() as patch:
        patch.setattr(Drive, "get_file", refuse)
        said = run(capsys, "preview")[1]
    assert "not now" in said and "would make" not in said and outcomes(world) == ["pending"]
    code, said = apply(capsys)
    assert code == 0 and world.content[DOC_ID].text == "a - b\n", said


SECOND = "document-the-second"


@pytest.fixture
def two(world, home, capsys):
    """Two approved changes, each in a file of its own."""
    (home / "rules.toml").write_text(DASH.format("Old/*"), "utf-8")
    assert run(capsys, "learn")[0] == 0
    for n, fid in enumerate((DOC_ID, SECOND), 50):
        world.add(fid, f"Day #{n}", texts("a — b"), "folder-Notes")
    run(capsys, "review", DOC_ID, SECOND, "--rules-only")
    world.decide("Approve")
    world.writes.clear()
    return world


@pytest.mark.parametrize("error", [http_error(403, "insufficientFilePermissions"),
                                   http_error(404), http_error(403, "domainPolicy"),
                                   http_error(500)])  # fmt: skip
def test_a_file_that_is_out_of_reach_does_not_keep_the_others_waiting(two, capsys, error):
    two.metas[DOC_ID]["ownedByMe"] = False
    two.fail["get", DOC_ID] = error
    code, said = apply(capsys)
    assert code == 1 and two.content[SECOND].text == "a - b\n", said
    assert two.content[DOC_ID].text == "a — b\n"


@pytest.fixture
def unread(two, capsys):
    """The last scan could not read one of the two, so it is looked up again."""
    two.metas["folder-Notes"]["name"] = "Papers"
    two.fail["doc", DOC_ID] = http_error(400)
    run(capsys, "check", "--all")
    del two.fail["doc", DOC_ID]
    return two


@pytest.mark.parametrize("status", [403, 500])
def test_a_folder_that_cannot_be_looked_up_does_not_keep_the_others_waiting(unread, capsys, status):
    unread.folder("Tour")
    put_in(unread, [DOC_ID], "folder-Tour")
    unread.fail["get", "folder-Tour"] = http_error(status)
    code, said = apply(capsys)
    assert code == 1 and "could not be read" in said, said
    assert unread.content[SECOND].text == "a - b\n" and unread.content[DOC_ID].text == "a — b\n"


@pytest.mark.parametrize("error", [http_error(401), RefreshError("expired")])
def test_an_answer_that_every_file_would_get_ends_the_run(unread, capsys, error):
    unread.fail["get", DOC_ID] = error
    code, said = run(capsys, "preview")
    assert code == 2 and "login again" in said and "is approved" not in said


def test_an_office_file_stays_if_its_conversion_does_not_follow_any_more(
    world, home, capsys, monkeypatch
):
    rules = test_files.RULES + '\n[[exempt]]\npath = "Old/*"\n'
    monkeypatch.setattr(test_files, "RULES", rules)
    test_files.add_office(world)
    test_files.review(world, home, capsys, test_files.GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, "trash")  # the Google file is complete and checked
    world.metas["folder-Notes"]["name"] = "Old"
    said = run(capsys, "preview")[1]
    assert "is approved, but" in said and "would make" not in said
    code, said = run(capsys, "apply", "--confirm", code_of(said))
    assert code == 1 and "applied" not in said and not world.metas[test_files.OLD].get("trashed")
    left = [m["name"] for m in world.metas.values() if not m.get("trashed")]
    assert not any("CONVERTING" in name for name in left)


@pytest.mark.parametrize(("step", "after"), [("stage", True), ("edit", True), ("trash", False)])
def test_a_conversion_waits_as_well_if_its_file_cannot_be_read(
    world, home, capsys, monkeypatch, step, after
):
    test_files.add_office(world)
    test_files.review(world, home, capsys, test_files.GOOGLE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, step, after=after)
    (path,) = home.glob("accounts/*/drive.sqlite")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE files SET facts = NULL WHERE id = ?", (test_files.OLD,))
    real = Drive.read

    def read(self, meta):
        if meta["id"] == test_files.OLD:
            raise Unreadable("not now")
        return real(self, meta)

    with monkeypatch.context() as patch:
        patch.setattr(Drive, "read", read)
        apply(capsys)
        assert not any(o.startswith("out of date") for o in outcomes(world))
        assert not world.metas[test_files.OLD].get("trashed")
    code, said = apply(capsys)
    assert code == 0 and world.metas[test_files.OLD]["trashed"], said


def test_a_check_that_read_fewer_rows_costs_no_approval(world, home, capsys):
    (home / "rules.toml").write_text(DASH.format("Old/*"), "utf-8")
    cells = {(r, 0): Cell("x") for r in range(15)} | {(14, 0): Cell("Start — end")}
    world.add("spreadsheet-to-change", "Log #1", SimBook({"Log": cells}), "folder-Notes", SHEET)
    run(capsys, "learn")
    run(capsys, "review", "spreadsheet-to-change", "--rules-only")
    world.decide("Approve")
    run(capsys, "check", "--all", "--max-rows", "5")
    code, said = apply(capsys)
    assert code == 0 and "Start - end" in world.content["spreadsheet-to-change"].text, said


def test_what_was_sent_waits_as_well_if_its_file_cannot_be_read(two, capsys, monkeypatch):
    stop_at(monkeypatch, capsys, "edit")
    two.metas["folder-Notes"]["name"] = "Papers"
    two.fail["doc", DOC_ID] = http_error(400)
    run(capsys, "check", "--all")
    del two.fail["doc", DOC_ID]
    real = Drive.read

    def read(self, meta):
        if meta["id"] == DOC_ID:
            raise Unreadable("not now")
        return real(self, meta)

    with monkeypatch.context() as patch:
        patch.setattr(Drive, "read", read)
        said = run(capsys, "preview")[1]
        assert "not now. If it has not arrived, it is not sent again" in said
        run(capsys, "apply", "--confirm", code_of(said))
    assert two.content[DOC_ID].text == "a — b\n" and two.content[SECOND].text == "a - b\n"
    assert [o.partition(":")[0] for o in outcomes(two)] == ["pending", "applied and verified"]
    code, said = apply(capsys)
    assert code == 0 and two.content[DOC_ID].text == "a - b\n", said


@pytest.mark.parametrize("what", ["rename", "move"])
def test_a_new_name_or_place_that_never_arrived_is_said(world, home, capsys, monkeypatch, what):
    rules = {"rename": '[[rule]]\nfeature = "name marker"\nforbidden = ["*"]\n',
             "move": '[[place]]\nname = "Plan*"\nfolder = "Invoices"\n'}  # fmt: skip
    exempt = '\n[[exempt]]\npath = "Old/*"\n'
    (home / "rules.toml").write_text(rules[what] + exempt, "utf-8")
    world.folder("Tour")
    world.add(DOC_ID, "Plan*", texts("x"), "folder-Tour")
    run(capsys, "learn")
    run(capsys, "review", DOC_ID, "--rules-only")
    world.decide("Approve")
    stop_at(monkeypatch, capsys, what)
    world.metas["folder-Tour"]["name"] = "Old"
    said = run(capsys, "preview")[1]
    assert "is approved, but" in said and "it is not sent again" in said
    assert "would make" not in said
    assert run(capsys, "apply", "--confirm", code_of(said))[0] == 1 and touched(world) == []
    assert world.metas[DOC_ID]["name"] == "Plan*"
    assert world.metas[DOC_ID]["parents"] == ["folder-Tour"]


def test_the_preview_shows_the_path_of_a_file_that_the_list_left_out(two, capsys, monkeypatch):
    two.metas["folder-Notes"]["name"] = "Papers"
    hide(two, monkeypatch, DOC_ID)
    said = run(capsys, "preview")[1]
    assert "Papers/Day #50" in said and "Papers/Day #51" in said and "Notes/" not in said


def test_a_move_by_name_is_not_made_when_the_file_has_another_name(world, home, capsys):
    world.add(DOC_ID, "Invoice 7", texts("x"), "folder-Notes")
    test_files.review(world, home, capsys, test_files.PLACE)
    world.decide("Approve")
    world.metas[DOC_ID]["name"] = "Letter 7"
    code, _ = apply(capsys)
    assert code == 1 and world.metas[DOC_ID]["parents"] == ["folder-Notes"]
    assert outcomes(world)[0].startswith("out of date")


def test_the_tools_own_move_that_arrived_gives_no_warning(world, home, capsys, monkeypatch):
    world.add(DOC_ID, "Invoice 7", texts("x"), "folder-Notes")
    test_files.review(world, home, capsys, test_files.PLACE)
    world.decide("Approve")
    stop_at(monkeypatch, capsys, "move", after=True)
    said = run(capsys, "preview")[1]
    assert "is approved, but" not in said
    code, said = run(capsys, "apply", "--confirm", code_of(said))
    assert code == 0 and world.metas[DOC_ID]["parents"] == ["folder-Invoices"], said


@pytest.mark.parametrize("raw", ["{", "without folders"])
def test_a_new_baseline_takes_the_place_of_one_that_cannot_be_used(tour, home, capsys, raw):
    """One is damaged. The other is from a version that did not note the folders."""
    (path,) = home.glob("accounts/*/drive.sqlite")
    with closing(sqlite3.connect(path)) as db, db:
        for fid, facts in db.execute("SELECT id, facts FROM baseline").fetchall():
            old = {k: v for k, v in json.loads(facts).items() if k != "folder_ids"}
            db.execute("UPDATE baseline SET facts = ? WHERE id = ?",
                       (raw if raw == "{" else json.dumps(old), fid))  # fmt: skip
    code, said = run(capsys, "learn", "--refresh")
    assert code == 0 and "Baseline of 19 files" in said


def test_the_store_knows_where_files_are_after_each_step(tmp_path):
    store = Store(tmp_path / "s.sqlite", "x")
    [now] = moved(FIVE[:1], "B").values()
    store.save(FIVE[0], 5)
    store.now_at([{"id": "file 0", "path": now.path, "folder_ids": now.folder_ids, "name": "N0"}])
    assert store.places()["file 0"].path == "B/N0" and store.located("file 0")
    store.save(FIVE[0], 5)  # read again, after this tool changed it
    assert store.places()["file 0"].path == "A/N0"
    store.forget("file 0")
    assert store.places() == {} and not store.located("file 0")
    store.close()


def test_a_rule_holds_wherever_the_other_files_are(world, home, capsys):
    world.add(DOC_ID, "Day #50", texts("a — b"), "folder-Notes")
    (home / "rules.toml").write_text('[[rule]]\nfeature = "dash"\nallowed = ["hyphen"]\n', "utf-8")
    assert run(capsys, "learn")[0] == 0 and run(capsys, "review", DOC_ID, "--rules-only")[0] == 0
    world.decide("Approve")
    put_in(world, TWELVE, "folder-Invoices")
    code, said = apply(capsys)
    assert code == 0 and world.content[DOC_ID].text == "a - b\n", said


def test_a_move_to_the_home_of_a_category_that_has_moved(world, home, capsys):
    world.folder("Bills")
    for n in range(6):
        world.add(f"document-of-bill-{n}", f"Bill: {n}", texts("x"), "folder-Invoices")
    world.add(DOC_ID, "Bill: 50", texts("x"), "folder-Notes")
    run(capsys, "learn")
    run(capsys, "review", DOC_ID)
    world.decide("Approve", Operation="move the file")
    put_in(world, [f"document-of-bill-{n}" for n in range(6)], "folder-Bills")
    code, _ = apply(capsys)
    assert code == 1 and world.metas[DOC_ID]["parents"] == ["folder-Notes"]
    run(capsys, "review", "--renew")
    world.decide("Approve", Operation="move the file", Outcome="pending")
    code, said = apply(capsys)
    assert world.metas[DOC_ID]["parents"] == ["folder-Bills"], said


@pytest.mark.parametrize("arrived", [False, True])
def test_a_run_that_was_stopped_and_evidence_that_moved_since(
    approved, capsys, monkeypatch, arrived
):
    """What never arrived is not sent without its evidence. What arrived is said to be done."""
    stop_at(monkeypatch, capsys, "edit", after=arrived)
    put_in(approved, TOUR, "folder-Menu")
    sent = len(touched(approved))
    said = run(capsys, "preview")[1]
    code, _ = run(capsys, "apply", "--confirm", code_of(said))
    assert len(touched(approved)) == sent and ("Papyrus" in fonts(approved)) != arrived
    if arrived:
        assert code == 0 and "Lora" in fonts(approved)
    else:
        assert code == 1 and outcomes(approved)[0].startswith("out of date")


def test_an_approval_waits_when_it_is_not_known_where_the_files_are(approved, capsys, monkeypatch):
    code = code_of(run(capsys, "preview")[1])
    put_in(approved, TOUR, "folder-Menu")
    approved.fail["list", ""] = [http_error(500)] * 99
    assert run(capsys, "preview")[0] in (2, 3)
    assert run(capsys, "apply", "--confirm", code)[0] in (2, 3)
    assert touched(approved) == []


def test_spreadsheets_go_by_their_folder_too():
    files = [doc(n, "A", kind="sheet", dash="en dash") for n in range(5)]
    rest = [doc(100 + n, f"Folder {n}", kind="sheet", dash="hyphen") for n in range(30)]
    odd = doc(50, "A", kind="sheet", dash="em dash")
    assert "5 of the 5 other Google Sheets in this folder" in evidence(odd, rest + files)[0]
    assert "in this folder" not in evidence(odd, rest + files, moved(files, "B"))[0]
