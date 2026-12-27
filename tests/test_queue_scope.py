"""A file can wait for minutes between the listing and its turn. Whether it still is in the
person's own My Drive is looked up right before it is read, with the folders as they are then."""

import json

import pytest

from drivenorm import drive
from drivenorm.normalize import google as writing
from drivenorm.normalize import review as sheets
from drivenorm.normalize.plan import Planner
from tests import test_files
from tests.support import DOCX, FakeGoogle, http_error, run
from tests.test_fifth_audit import OUT, put, texts, theirs
from tests.test_files import review
from tests.test_normalize import apply, touched
from tests.test_scope import saved, true_label
from tests.workspace import Para, SimDoc, look

home, world = test_files.home, test_files.world
LATE = "document-that-waits"
FAR = OUT | {
    "in a folder that left": lambda w: w.metas["folder-Inner"].update(parents=[theirs(w)]) or {},
    "deleted": lambda w: w.metas.pop(LATE) and {},
}


@pytest.fixture
def waiting(world):
    """A file two folders deep. Both folders are in the listing."""
    world.folder("Outer")
    world.folder("Inner", "folder-Outer")
    world.add(LATE, "Day #50", SimDoc(Para.of(("a — b", look("Papyrus", 12)))), "folder-Inner")
    return world


def after_the_listing(world, monkeypatch, happens):
    """``happens`` once the list is complete, when the files wait to be read."""
    real = drive.Drive.list_files

    def list_files(self, *args):
        files = real(self, *args)
        happens()
        return files

    monkeypatch.setattr(drive.Drive, "list_files", list_files)


def go(world, how):
    change = FAR[how](world)
    if LATE in world.metas:
        world.metas[LATE] |= change


@pytest.mark.parametrize("how", FAR)
def test_a_file_that_leaves_while_it_waits_is_not_read(waiting, home, capsys, monkeypatch, how):
    after_the_listing(waiting, monkeypatch, lambda: go(waiting, how))
    code, said = run(capsys, "learn")
    assert code == 0 and LATE not in waiting.reads("doc"), said
    assert "left out: " in said
    assert LATE not in saved(home)[1] and true_label(home)
    assert "Papyrus" not in json.dumps(saved(home)[1])


@pytest.mark.parametrize("how", FAR)
def test_what_was_learned_from_it_goes_too(waiting, home, capsys, monkeypatch, how):
    assert run(capsys, "learn")[0] == 0
    before = saved(home)
    assert LATE in before[1]
    waiting.edit(LATE, lambda d: d.tabs[0][1][""].append(Para.of(("more", look("Papyrus", 12)))))
    reads = len(waiting.reads("doc"))
    after_the_listing(waiting, monkeypatch, lambda: go(waiting, how))
    out = home / "report.json"
    code, said = run(capsys, "check", "--all", "--json", out)
    assert code == 0 and len(waiting.reads("doc")) == reads, said
    info, facts = saved(home)
    assert facts == {i: f for i, f in before[1].items() if i != LATE} and true_label(home)
    told = json.loads(out.read_text("utf-8"))
    assert told["baseline"]["baseline_id"] == info["baseline_id"] and "Papyrus" not in str(told)


def test_the_folders_of_the_listing_let_nothing_in(waiting, home, capsys, monkeypatch):
    """The folder is known from the listing, and that said it is in My Drive."""
    api = drive.Drive(waiting, waiting, waiting, waiting)
    (meta,) = [f for f in api.list_files() if f["id"] == LATE]
    assert api.known["folder-Inner"]["parents"] == ["folder-Outer"]
    waiting.metas["folder-Outer"]["parents"] = [theirs(waiting)]
    assert api.why_outside(meta)
    with pytest.raises(drive.OutOfScope):
        api.read(meta)
    with pytest.raises(drive.DriveError, match="not in a folder of your own"):
        api.get_file(LATE)
    assert waiting.reads("doc") == []


@pytest.mark.parametrize("what", [LATE, "folder-Inner"])
def test_without_an_answer_it_is_not_read_and_not_forgotten(
    waiting, home, capsys, monkeypatch, what
):
    assert run(capsys, "learn")[0] == 0
    before = saved(home)
    waiting.edit(LATE, lambda d: d.tabs[0][1][""].append(Para.of(("more", look("Papyrus", 12)))))
    reads = len(waiting.reads("doc"))
    after_the_listing(waiting, monkeypatch, lambda: waiting.fail.update(
        {("get", what): http_error(403, "domainPolicy")}))  # fmt: skip
    code, said = run(capsys, "check", "--all")
    assert code == 1 and "not read: Day #50: Google answered 403" in said
    assert len(waiting.reads("doc")) == reads and saved(home) == before


def test_it_is_looked_up_before_every_new_attempt(waiting, home, capsys):
    """The first answer is an error. While the program waits, the file is given away."""

    class Leaves(list):
        def pop(self, n):
            waiting.metas[LATE]["ownedByMe"] = False
            return super().pop(n)

    waiting.fail["doc", LATE] = Leaves([http_error(500)])
    code, said = run(capsys, "learn")
    assert code == 0 and "belongs to someone else" in said
    assert waiting.reads("doc").count(LATE) == 1 and LATE not in saved(home)[1]


KINDS = {
    "doc": ("application/vnd.google-apps.document", "doc"),
    "sheet": ("application/vnd.google-apps.spreadsheet", "book"),
    "slides": ("application/vnd.google-apps.presentation", "deck"),
    "Word": (DOCX, "media"),
}


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_of_file_is_looked_up_first(world, kind):
    mime, call = KINDS[kind]
    world.add("a-file-of-some-kind", "Day #51", None, "folder-Notes", mime=mime)
    api = drive.Drive(world, world, world, world)
    (meta,) = [f for f in api.list_files() if f["id"] == "a-file-of-some-kind"]
    world.metas["folder-Notes"]["parents"] = [theirs(world)]
    with pytest.raises(drive.OutOfScope):
        api.read(meta)
    assert world.reads(call) == []


def test_a_spreadsheet_is_looked_up_before_each_part(google_book):
    """Its tabs are read one after the other, with a wait in between."""
    google, api = google_book
    real = api.book.__func__

    def leave(self, *args):
        self._sheets_pace.wait = lambda: google.metas["folder-Notes"].update(
            parents=["folder-Else"] if google.reads("book") else ["root"])  # fmt: skip
        return real(self, *args)

    api.book = leave.__get__(api)
    (meta,) = api.list_files()
    with pytest.raises(drive.OutOfScope):
        api.read(meta)
    assert len(google.reads("book")) == 1  # the names of the tabs, and no cell


@pytest.fixture
def google_book():
    google = FakeGoogle()
    google.folder("Notes")
    google.metas["folder-Else"] = {"id": "folder-Else", "name": "Else", "mimeType": drive.FOLDER}
    tab = {"title": "A", "gridProperties": {"rowCount": 2, "columnCount": 2}}
    book = ({"sheets": [{"properties": tab}]}, {"A": {}})
    google.add("a-book-of-some-kind", "Log #1", book, "folder-Notes",
               mime=KINDS["sheet"][0])  # fmt: skip
    return google, drive.Drive(google, google, google, google)


def test_a_file_that_moved_inside_the_drive_is_read_with_its_new_place(
    waiting, home, capsys, monkeypatch
):
    after_the_listing(waiting, monkeypatch,
                      lambda: waiting.metas[LATE].update(parents=["folder-Notes"]))  # fmt: skip
    assert run(capsys, "learn")[0] == 0
    facts = json.loads(saved(home)[1][LATE])
    assert facts["path"] == "Notes/Day #50" and facts["folder_ids"] == ["folder-Notes", "root"]


def test_a_change_while_it_is_read_is_seen_by_the_next_scan(waiting, home, capsys):
    """What is kept is the date from before the reading, not a later one."""
    waiting.before["doc", LATE] = lambda: waiting.metas[LATE].update(
        modifiedTime="2026-05-05T00:00:00Z")  # fmt: skip
    run(capsys, "learn")
    reads = waiting.reads("doc").count(LATE)
    run(capsys, "check", "--all")
    assert waiting.reads("doc").count(LATE) == reads + 1


def test_a_review_reads_nothing_that_left_since_the_scan(waiting, home, capsys, monkeypatch):
    assert run(capsys, "learn")[0] == 0
    waiting.calls.clear()
    real = Planner.plan

    def plan(self, *args):
        waiting.metas["folder-Outer"]["parents"] = [theirs(waiting)]
        return real(self, *args)

    monkeypatch.setattr(Planner, "plan", plan)
    said = run(capsys, "review", LATE)[1]
    assert "There is nothing to propose" in said and LATE not in waiting.reads("doc")


# --- the Sheets of this tool are left alone outside My Drive -------------------

SHEET_FAR = {k: v for k, v in OUT.items() if k != "in the trash"}


def state(world, fid):
    return json.dumps([world.metas[fid], world.grids[fid]], sort_keys=True)


@pytest.mark.parametrize("how", SHEET_FAR)
@pytest.mark.parametrize("command", [["preview"], ["apply"], ["review", "--renew"]])
def test_a_review_sheet_outside_is_not_read_and_not_changed(world, home, capsys, how, command):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    fid = world.sheet
    world.metas[fid] |= SHEET_FAR[how](world)
    before = state(world, fid)
    code, said = run(capsys, *command)
    assert code == 2 and "Move it back" in said and "--give-up" in said, said
    assert state(world, fid) == before and touched(world) == []


@pytest.mark.parametrize("how", SHEET_FAR)
def test_giving_up_leaves_it_too_and_says_so(world, home, capsys, how):
    put(world, texts("a — b"))
    review(world, home, capsys)
    fid = world.sheet
    world.metas[fid] |= SHEET_FAR[how](world)
    before = state(world, fid)
    code, said = run(capsys, "review", "--give-up")
    assert code == 0 and "The Sheet was not moved to the trash: " in said
    assert state(world, fid) == before and touched(world) == []
    assert run(capsys, "preview")[0] == 2  # there is no review any more


def test_back_in_my_drive_it_goes_on(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    fid, here = world.sheet, world.metas[world.sheet]["parents"]
    world.metas[fid]["parents"] = [theirs(world)]
    assert run(capsys, "preview")[0] == 2
    world.metas[fid]["parents"] = here
    assert apply(capsys)[0] == 0 and world.metas[fid]["trashed"]


def test_a_sheet_that_leaves_during_the_run_gets_nothing_more(world, home, capsys, monkeypatch):
    """What was changed in the files is saved and said, and the Sheet stays as it was."""
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    fid, held = world.sheet, []
    here = world.metas[fid]["parents"]
    real = sheets.show_outcomes

    def leaves(*args):
        if not held:
            world.metas[fid]["parents"] = [theirs(world)]
            held.append(state(world, fid))
        return real(*args)

    monkeypatch.setattr(sheets, "show_outcomes", leaves)
    code, said = apply(capsys)
    assert code == 1 and "was left as it is" in said and "applied and verified" in said
    assert [state(world, fid)] == held
    world.metas[fid]["parents"] = here
    done = len(touched(world))
    assert apply(capsys)[0] == 0 and world.metas[fid]["trashed"]
    assert len(touched(world)) == done  # nothing was done twice


def test_a_sheet_that_leaves_right_before_the_trash_stays(world, home, capsys, monkeypatch):
    put(world, texts("a — b"))
    review(world, home, capsys)
    fid, real = world.sheet, writing.trash

    def trash(drive_, which, look_):
        world.metas[fid]["parents"] = [theirs(world)]
        return real(drive_, which, look_)

    monkeypatch.setattr(writing, "trash", trash)
    assert "was not moved to the trash" in run(capsys, "review", "--give-up")[1]
    assert not world.metas[fid].get("trashed")


def test_an_unfinished_report_outside_is_left_and_a_new_one_made(world, home, capsys):
    put(world, texts("a — b"))
    run(capsys, "learn")
    world.fail["update", "*"] = [http_error(400)]
    assert run(capsys, "check", "--all", "--sheet")[0] == 2
    (old,) = [i for i in world.grids]
    world.metas[old]["parents"] = [theirs(world)]
    before = state(world, old)
    world.fail.clear()
    assert run(capsys, "check", "--all", "--sheet")[0] == 0
    assert state(world, old) == before and len(world.grids) == 2
