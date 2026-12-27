"""``review`` reads files to propose changes. Whether a file still is in the person's own My Drive
is looked up right before each of these requests, and before each new attempt."""

import pytest

from tests import test_files
from tests.support import DOC, SHEET, SLIDES, http_error, run
from tests.test_fifth_audit import OUT, texts, theirs
from tests.test_files import RULES, add_office
from tests.workspace import Cell, Para, SimBook, SimDeck, look

home, world = test_files.home, test_files.world
FID = "file-to-look-at-again"
READS = {"doc", "deck", "book", "media", "comments"}
# What is read of each kind of file: the request that a new attempt is made of.
CASES = [("doc", "doc"), ("doc", "comments"), ("deck", "deck"), ("deck", "comments"),
         ("book", "book"), ("office", "comments"), ("office", "media")]  # fmt: skip


def scanned(world, home, capsys, kind):
    """A Drive that was read, with one file that breaks a rule. Returns its ID."""
    if kind == "office":  # that such files are unusual is learned, so the Drive needs a habit
        fid = test_files.OLD
        add_office(world)
        for n in range(12):
            book = test_files.book(cells={}, plain=True)
            world.add(f"spreadsheet-no-{n:03}", f"Log #{n + 100}", book, "folder-Notes", SHEET)
            deck = SimDeck([[Para.of((f"Text {n}", look("Georgia")))]])
            world.add(f"presentation-no-{n:03}", f"Talk #{n + 100}", deck, "folder-Notes", SLIDES)
    else:
        fid = FID
        content, mime = {
            "doc": (texts("a — b"), DOC),
            "deck": (SimDeck([texts("a — b").tabs[0][1][""]]), SLIDES),
            "book": (SimBook({"A": {(0, 0): Cell("a — b")}}), SHEET),
        }[kind]
        world.add(fid, "Day #50", content, "folder-Notes", mime=mime)
    (home / "rules.toml").write_text(RULES.format(""), "utf-8")
    code, said = run(capsys, "learn")
    assert code == 0, said
    world.calls.clear()
    return fid


def propose(capsys, fid):
    return run(capsys, "review", fid)


def reads(world, fid):
    return [name for name, i in world.calls if i == fid and name in READS]


@pytest.mark.parametrize("kind", ["doc", "deck", "book", "office"])
def test_each_read_comes_right_after_a_look_at_file_and_folder(world, home, capsys, kind):
    fid = scanned(world, home, capsys, kind)
    code, said = propose(capsys, fid)
    assert code == 0 and "There is nothing to propose" not in said, said
    assert reads(world, fid)
    for n, (name, i) in enumerate(world.calls):
        if i == fid and name in READS:
            assert world.calls[n - 2 : n] == [("get", fid), ("get", "folder-Notes")], (name, n)


@pytest.mark.parametrize("how", ["of someone else", "in a folder of someone else", "in the trash"])
@pytest.mark.parametrize("error", [500, 429])
@pytest.mark.parametrize(("kind", "call"), CASES)
def test_a_file_that_leaves_before_a_new_attempt_is_not_read(
    world, home, capsys, kind, call, error, how
):
    """Google answers with an error, and while the program waits the file goes."""
    fid = scanned(world, home, capsys, kind)

    class Leaves(list):
        def pop(self, n):
            world.metas[fid] |= OUT[how](world)
            return super().pop(n)

    world.fail[call, fid] = Leaves([http_error(error)])
    code, said = propose(capsys, fid)
    assert reads(world, fid).count(call) == 1, said  # the one that failed
    assert reads(world, fid)[-1] == call  # and nothing after it
    assert code == 0 and "There is nothing to propose" in said and world.made == []


@pytest.mark.parametrize(("kind", "first", "second"), [
    ("doc", "doc", "comments"), ("deck", "deck", "comments"),
    ("office", "comments", "media")])  # fmt: skip
def test_a_folder_that_leaves_between_two_reads(world, home, capsys, kind, first, second):
    fid = scanned(world, home, capsys, kind)
    world.before[first, fid] = lambda: world.metas["folder-Notes"].update(parents=[theirs(world)])
    said = propose(capsys, fid)[1]
    assert reads(world, fid) == [first], said
    assert second not in reads(world, fid) and "There is nothing to propose" in said


def test_a_spreadsheet_that_leaves_before_its_cells_are_read(world, home, capsys):
    fid = scanned(world, home, capsys, "book")
    world.before["book", fid] = lambda: world.metas[fid].update(ownedByMe=False)
    said = propose(capsys, fid)[1]
    assert reads(world, fid) == ["book"], said  # the names of the tabs, and no cell


def test_the_other_files_are_still_proposed(world, home, capsys):
    fid = scanned(world, home, capsys, "doc")
    world.add("file-that-stays-here", "Day #51", texts("c — d"), "folder-Notes")
    world.before["doc", fid] = lambda: world.fail.update({("comments", fid): [http_error(500)]})
    run(capsys, "learn")
    world.before["comments", fid] = lambda: world.metas[fid].update(ownedByMe=False)
    code, said = run(capsys, "review", "--all", "--rules-only")
    assert code == 0, said
    assert {r["File"] for r in world.rows()} == {"Day #51"}


@pytest.mark.parametrize(("kind", "call"), CASES)
def test_a_new_attempt_works_when_the_file_stays(world, home, capsys, kind, call):
    fid = scanned(world, home, capsys, kind)
    world.fail[call, fid] = [http_error(500)]
    code, said = propose(capsys, fid)
    assert code == 0 and "There is nothing to propose" not in said, said
    assert world.rows()


def test_without_an_answer_the_file_is_not_read_and_that_is_said(world, home, capsys):
    fid = scanned(world, home, capsys, "doc")
    world.before["doc", fid] = lambda: world.fail.update(
        {("get", fid): http_error(403, "domainPolicy")})  # fmt: skip
    code, said = propose(capsys, fid)
    assert reads(world, fid) == ["doc"] and code == 1, said
    assert "Google answered 403" in said


def test_renewing_does_not_read_a_file_that_left(world, home, capsys):
    fid = scanned(world, home, capsys, "doc")
    propose(capsys, fid)
    world.edit(fid, lambda d: d.tabs[0][1][""].extend(texts("c — d").tabs[0][1][""]))
    world.decide("Approve")
    said = run(capsys, "preview")[1]
    run(capsys, "apply", "--confirm", test_files.code_of(said))
    before = len(world.rows())

    class Leaves(list):
        def pop(self, n):
            world.metas[fid]["ownedByMe"] = False
            return super().pop(n)

    world.fail["comments", fid] = Leaves([http_error(500)])
    count = reads(world, fid).count("comments")
    run(capsys, "review", "--renew")
    assert reads(world, fid).count("comments") == count + 1
    assert len(world.rows()) == before
