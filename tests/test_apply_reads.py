"""``apply`` reads files before and after it changes them, and when the person says that something
was done by hand. Whether a file still is in the person's own My Drive is looked up right before
each of these requests, and before each new attempt."""

import pytest

from tests import test_files
from tests.support import DOC, SHEET, SLIDES, committed, http_error, run
from tests.test_fifth_audit import OUT, texts
from tests.test_files import GOOGLE, OLD, add_office, book, review
from tests.test_normalize import code_of, outcomes, touched
from tests.workspace import Cell, SimDeck

home, world = test_files.home, test_files.world
FID = "file-to-look-at-again"
READS = {"doc", "deck", "book", "cells", "media", "comments"}
CHANGES = {"doc": "docs batch", "deck": "deck batch"}  # and of a spreadsheet: "batch"
WRITES = {"docs batch", "deck batch", "batch"}
AWAY = ["of someone else", "in a folder of someone else"]


def approved(world, home, capsys, kind, answer="Approve"):
    """A review of one file, decided. Returns the ID of the file and the code of the preview."""
    if kind == "office":
        add_office(world)
        review(world, home, capsys, GOOGLE)
    else:
        content, mime = {
            "doc": (texts("a — b"), DOC),
            "deck": (SimDeck([texts("a — b").tabs[0][1][""]]), SLIDES),
            "book": (book(), SHEET),
            "formula": (book(cells={(3, 3): Cell(
                lambda b: int(b.shows("Log", (0, 0)) == "Start — end"),
                formula='=COUNTIF(A1,"…")')}), SHEET),
        }[kind]  # fmt: skip
        world.add(FID, "Day #50", content, "folder-Notes", mime=mime)
        review(world, home, capsys)
    world.decide(answer)
    said = run(capsys, "preview")[1]
    world.calls.clear()
    return OLD if kind == "office" else FID, code_of(said)


def go(capsys, code):
    return run(capsys, "apply", "--confirm", code)


def sheets(world):
    return [m["id"] for m in world.made if "drivenormReport" in m.get("properties", {})]


def reads(world):
    """What is read of the person's files, and of those that a conversion makes."""
    own = {*sheets(world)}
    return [(n, name, fid) for n, (name, fid) in enumerate(world.calls)
            if name in READS and fid not in own]  # fmt: skip


def unseen(world):
    return [(name, fid) for n, name, fid in reads(world)
            if world.calls[n - 2 : n] != [("get", fid), ("get", "folder-Notes")]]  # fmt: skip


KINDS = ["doc", "deck", "book", "formula", "office"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("lost", [False, True])
def test_each_read_comes_right_after_a_look_at_file_and_folder(world, home, capsys, kind, lost):
    fid, code = approved(world, home, capsys, kind)
    if lost and kind != "office":  # then it is read again, to see whether the change arrived
        world.fail[CHANGES.get(kind, "batch"), fid] = [http_error(500), committed(http_error(500))]
    said = go(capsys, code)[1]
    assert len(reads(world)) >= 3, said
    assert unseen(world) == []


@pytest.mark.parametrize("kind", ["doc", "deck", "book"])
def test_what_was_done_by_hand_is_looked_up_first(world, home, capsys, kind):
    _, code = approved(world, home, capsys, kind, "Done manually")
    assert go(capsys, code)[0] == 1 and "still in the file" in outcomes(world)[0]
    assert reads(world) and unseen(world) == []


@pytest.mark.parametrize("how", [*AWAY, "in the trash"])
@pytest.mark.parametrize("error", [500, 429])
@pytest.mark.parametrize(("kind", "call"), [("doc", "doc"), ("deck", "deck"), ("book", "book")])
def test_done_by_hand_in_a_file_that_leaves_before_a_new_attempt(
    world, home, capsys, kind, call, error, how
):
    fid, code = approved(world, home, capsys, kind, "Done manually")
    world.fail[call, fid] = leaves(world, fid, how, error)
    assert go(capsys, code)[0] == 1
    assert [name for _, name, _ in reads(world)] == [call]  # the one that failed
    assert "could not be checked" in str(outcomes(world)) and touched(world) == []


@pytest.mark.parametrize("how", AWAY)
def test_done_by_hand_in_a_file_that_left_is_not_read(world, home, capsys, how):
    """It leaves between the listing at the start of ``apply`` and its turn."""
    fid, code = approved(world, home, capsys, "doc", "Done manually")
    world.before["values get", world.sheet] = lambda: world.metas[fid].update(OUT[how](world))
    assert go(capsys, code)[0] == 1
    assert reads(world) == [] and "could not be checked" in outcomes(world)[0]


def leaves(world, fid, how, error):
    """Google answers with an error, and while the program waits the file goes."""

    class Leaves(list):
        def pop(self, n):
            world.metas[fid] |= OUT[how](world)
            return super().pop(n)

    return Leaves([http_error(error)])


@pytest.mark.parametrize("how", [*AWAY, "in the trash"])
@pytest.mark.parametrize("error", [500, 429])
@pytest.mark.parametrize(("kind", "call"), [
    ("doc", "doc"), ("doc", "comments"), ("deck", "deck"), ("deck", "comments"),
    ("book", "book"), ("book", "cells"), ("office", "comments"), ("office", "media")])  # fmt: skip
def test_a_file_that_leaves_before_a_new_attempt_is_not_read_or_changed(
    world, home, capsys, kind, call, error, how
):
    fid, code = approved(world, home, capsys, kind)
    before = None if kind == "office" else world.content[fid].text
    world.fail[call, fid] = leaves(world, fid, how, error)
    status, said = go(capsys, code)
    assert status == 1, said
    names = [name for _, name, i in reads(world) if i == fid]
    assert names.count(call) == 1 and names[-1] == call, said
    assert touched(world) == [] and "applied and verified" not in said
    if before:
        assert world.content[fid].text == before
    else:
        assert not [m for m in world.made if m["id"] not in sheets(world)]


# --- it leaves at any moment ----------------------------------------------------


def after_read(world, monkeypatch, number, how, which=lambda fid: True):
    """The file that is read leaves right after the request with this number that reads or
    changes one. Returns what was asked of it since."""
    real, seen, gone = world._answer, [], {}

    def answer(call, fid, reply):
        request = real(call, fid, reply)
        ask = request.answer

        def then():
            if fid in gone and call in READS | WRITES:
                gone[fid].append(call)
            result = ask()
            if call in READS | WRITES and fid not in sheets(world) and which(fid):
                seen.append((call, fid))
                if len(seen) == number:
                    gone[fid] = []
                    world.metas[fid] |= OUT[how](world)
            return result

        request.answer = then
        return request

    monkeypatch.setattr(world, "_answer", answer)
    return seen, gone


# How many requests read or change the file, if nothing happens.
MOMENTS = [(kind, n) for kind, count in
           {"doc": 6, "deck": 6, "book": 9, "formula": 13, "office": 12}.items()
           for n in range(1, count + 1)]  # fmt: skip


@pytest.mark.parametrize("how", AWAY)
@pytest.mark.parametrize(("kind", "number"), MOMENTS)
def test_whatever_the_moment_nothing_more_is_asked_of_it_and_it_can_go_on(
    world, home, capsys, monkeypatch, kind, number, how
):
    fid, code = approved(world, home, capsys, kind)
    metas = {i: dict(m) for i, m in world.metas.items()}
    with monkeypatch.context() as patch:
        _, gone = after_read(world, patch, number, how)
        status, said = go(capsys, code)
    assert len(gone) == 1, "there are fewer requests than this test thinks"
    ((left, asked),) = gone.items()
    assert asked == [], said
    # Nothing is lost: there is the file, and for an Office file it or a checked new one.
    assert fid in world.metas and (kind != "office" or left != OLD or status == 1)
    if kind == "office":
        if world.metas[OLD].get("trashed") and "applied and verified" not in said:
            # The new file was checked, and left right before it got its name.
            assert "did not get its name" in said and not world.metas[left].get("trashed")
            assert left != OLD and "Start - end" in world.content[left].text
        return
    text, sent = world.content[fid].text, touched(world)
    # Back in My Drive. What was done is not done twice.
    world.metas[fid] |= {k: metas[fid].get(k) for k in ("parents", "ownedByMe")}
    run(capsys, "review", "--renew")
    again = run(capsys, "preview")[1]
    if "--confirm" in again:
        go(capsys, code_of(again))
    if sent and kind != "formula":
        assert world.content[fid].text == text and touched(world) == sent
    assert "—" in text or "-" in text


@pytest.mark.parametrize("how", AWAY)
def test_a_change_that_was_sent_and_not_checked_says_so(world, home, capsys, how):
    fid, code = approved(world, home, capsys, "doc")
    real = world._answer

    def answer(call, i, reply):
        request = real(call, i, reply)
        ask = request.answer

        def then():
            result = ask()
            if (call, i) == ("docs batch", fid):
                world.metas[fid] |= OUT[how](world)
            return result

        request.answer = then
        return request

    world._answer = answer
    status, said = go(capsys, code)
    assert status == 1 and "applied and verified" not in said
    assert "the change was sent, and what became of it could not be checked: the file" in said
    assert "Version history" in said and touched(world) == [("docs batch", fid)]


@pytest.mark.parametrize("how", AWAY)
def test_an_office_file_that_leaves_right_before_the_trash_stays(
    world, home, capsys, monkeypatch, how
):
    """The last look for comments is one more reading of it."""
    _, code = approved(world, home, capsys, "office")
    count = []

    def of_office(fid):
        return fid == OLD and not count.append(1)

    # Its comments and its content before the conversion, and its comments once more after it.
    world_seen, gone = after_read(world, monkeypatch, 2, how, of_office)
    status, said = go(capsys, code)
    assert status == 1 and gone == {OLD: []}, said
    assert world_seen[:2] == [("comments", OLD), ("media", OLD)]
    assert not world.metas[OLD].get("trashed")


@pytest.mark.parametrize("how", AWAY)
def test_a_converted_file_that_leaves_is_left_and_the_office_file_kept(
    world, home, capsys, monkeypatch, how
):
    _, code = approved(world, home, capsys, "office")
    _, gone = after_read(world, monkeypatch, 1, how, lambda fid: fid != OLD)
    status, said = go(capsys, code)
    ((made, asked),) = gone.items()
    assert status == 1 and asked == [], said
    assert "was left where it is" in said and not world.metas[made].get("trashed")
    assert not world.metas[OLD].get("trashed")


@pytest.mark.parametrize("kind", KINDS)
def test_a_new_attempt_works_when_the_file_stays(world, home, capsys, kind):
    fid, code = approved(world, home, capsys, kind)
    for call in READS:
        world.fail[call, fid] = [http_error(500)]
    status, said = go(capsys, code)
    assert "applied and verified" in said, said
    assert status == (0 if kind in ("doc", "deck", "office") else 1), said
    assert unseen(world) == []


def test_the_other_files_are_still_changed(world, home, capsys):
    world.add("file-that-stays-here", "Day #51", texts("c — d"), "folder-Notes")
    fid, code = approved(world, home, capsys, "doc")
    world.fail["doc", fid] = leaves(world, fid, AWAY[0], 500)
    status, said = go(capsys, code)
    assert status == 1 and world.content["file-that-stays-here"].text == "c - d\n", said
    assert world.content[fid].text == "a — b\n"
