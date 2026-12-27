"""The Sheets that this tool makes: they are looked up right before each request, also when they
are only read, and in a report the location opens the place itself."""

import io
import json
import re

import docx
import pytest

from drivenorm import drive, publish, store
from drivenorm.drive import Drive, OutOfScope
from drivenorm.normalize import review as sheets
from tests import test_files
from tests.support import DOCX, http_error, run
from tests.test_fifth_audit import DOC_ID, OUT, put, texts
from tests.test_files import SHEET, SLIDES, review
from tests.test_normalize import touched
from tests.test_scope import saved
from tests.workspace import Cell, Para, SimBook, SimDeck, SimDoc, Table, look

home, world = test_files.home, test_files.world
CONTENT = {"book", "values get", "values", "clear", "batch"}
AWAY = {k: v for k, v in OUT.items() if k != "in the trash"} | {"deleted": None}


def leave(world, fid, how):
    if AWAY[how] is None:
        del world.metas[fid]
    else:
        world.metas[fid] |= AWAY[how](world)


def used(world, fid):
    return [name for name, i in world.calls if i == fid and name in CONTENT]


def unseen(world, since=0):
    """Requests for a Sheet of this tool without a look at it right before."""
    calls = world.calls[since:]
    return [call for before, call in zip([("", ""), *calls], calls, strict=False)
            if call[0] in CONTENT and call[1].startswith("made-by-tool")
            and before != ("get", call[1])]  # fmt: skip


# --- every request, and every new attempt -------------------------------------


def test_every_request_for_a_report_comes_right_after_a_look(world, home, capsys):
    put(world, texts("a — b"))
    assert run(capsys, "check", "--all", "--sheet")[0] == 0
    first = len(world.calls)
    assert run(capsys, "check", "--all", "--sheet")[0] == 0  # it is there, and is compared
    (made,) = world.made
    assert "values get" in {n for n, i in world.calls[first:] if i == made["id"]}
    assert set(used(world, made["id"])) == CONTENT and unseen(world) == []


def test_every_request_for_a_review_comes_right_after_a_look(world, home, capsys):
    """Made, read for the preview, applied, proposed anew, and settled."""
    put(world, texts("a — b", "c — d"))
    review(world, home, capsys)
    world.decide("Approve")
    said = run(capsys, "preview")[1]
    more = Para.of(("e — f", look("Georgia", 12)))
    world.edit(DOC_ID, lambda d: d.tabs[0][1][""].append(more))
    run(capsys, "apply", "--confirm", re.search(r"--confirm (\w+)", said)[1])
    run(capsys, "review", "--renew")
    world.decide("Reject")
    said = run(capsys, "preview")[1]
    run(capsys, "apply", "--confirm", re.search(r"--confirm (\w+)", said)[1])
    (made,) = world.made
    assert set(used(world, made["id"])) == CONTENT and unseen(world) == []
    assert made["trashed"]


@pytest.mark.parametrize("call", ["values get", "book"])
@pytest.mark.parametrize("error", [500, 429])
def test_a_new_attempt_to_read_looks_again(world, home, capsys, call, error):
    """Google answers with an error, and while the program waits the Sheet is given away."""
    put(world, texts("a — b"))
    review(world, home, capsys)
    fid = world.sheet

    class Leaves(list):
        def pop(self, n):
            world.metas[fid]["ownedByMe"] = False
            return super().pop(n)

    world.fail[call, fid] = Leaves([http_error(error)])
    api, before = Drive(world, world, world, world), len(used(world, fid))
    with pytest.raises(OutOfScope, match="belongs to someone else"):
        if call == "book":
            sheets._book(api, fid)
        else:
            publish.stored(api, fid, "FINDINGS")
    assert len(used(world, fid)) == before + 1  # the one that failed


# --- it leaves at any moment ----------------------------------------------------


def after(world, monkeypatch, number, how):
    """The Sheet leaves right after the request with this number that goes to it."""
    real, seen = world._answer, []

    def answer(call, fid, reply):
        request = real(call, fid, reply)
        go = request.answer

        def then():
            result = go()
            if call in CONTENT and fid.startswith("made-by-tool") and fid in world.metas:
                seen.append(fid)
                if len(seen) == number:
                    leave(world, fid, how)
            return result

        request.answer = then
        return request

    monkeypatch.setattr(world, "_answer", answer)
    return seen


@pytest.mark.parametrize("how", ["of someone else", "in a folder of someone else", "deleted"])
@pytest.mark.parametrize("number", [1, 2, 3, 4, 5, 6, 7, 10, 15, 20, 21, 22])
def test_a_report_that_leaves_gets_no_request_any_more(
    world, home, capsys, monkeypatch, number, how
):
    put(world, texts("a — b"))
    run(capsys, "learn")
    seen = after(world, monkeypatch, number, how)
    code, said = run(capsys, "check", "--all", "--sheet")
    assert len(seen) == number and len(used(world, seen[0])) == number, said
    assert code == 2 and "The Sheet" in said, said


@pytest.mark.parametrize("how", ["of someone else", "in a folder of someone else", "deleted"])
@pytest.mark.parametrize("number", [1, 2, 3])
def test_a_finished_report_that_leaves_while_it_is_compared(
    world, home, capsys, monkeypatch, number, how
):
    put(world, texts("a — b"))
    run(capsys, "check", "--all", "--sheet")
    (made,) = world.made
    before = len(used(world, made["id"]))
    after(world, monkeypatch, number, how)
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 2 and "The Sheet" in said, said
    assert len(used(world, made["id"])) == before + number


@pytest.mark.parametrize("how", AWAY)
def test_decisions_are_not_read_from_a_sheet_that_left_a_moment_ago(
    world, home, capsys, monkeypatch, how
):
    """The first tab was read. The second one decides for whole files."""
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve remaining", "FILES")
    fid = world.sheet
    said = run(capsys, "preview")[1]
    code = re.search(r"--confirm (\w+)", said)[1]
    before = len(used(world, fid))
    after(world, monkeypatch, 1, how)
    for command in (["preview"], ["apply", "--confirm", code], ["review", "--renew"]):
        got, said = run(capsys, *command)
        assert got == 2, said
        assert len(used(world, fid)) == before + 1 and touched(world) == []


@pytest.mark.parametrize("how", ["of someone else", "in a folder of someone else"])
@pytest.mark.parametrize("number", range(1, 9))
def test_whatever_the_moment_no_change_is_lost_or_done_twice(
    world, home, capsys, monkeypatch, number, how
):
    """While ``apply`` runs the Sheet leaves. Back in My Drive, the review can be settled."""
    put(world, texts("a — b"))
    review(world, home, capsys)
    world.decide("Approve")
    fid = world.sheet
    code = re.search(r"--confirm (\w+)", run(capsys, "preview")[1])[1]
    here, count = json.loads(json.dumps(world.metas[fid])), len(used(world, fid))
    with monkeypatch.context() as patch:
        seen = after(world, patch, number, how)
        run(capsys, "apply", "--confirm", code)
    if len(seen) >= number:
        assert len(used(world, fid)) == count + number and not world.metas[fid].get("trashed")
    world.metas[fid] |= {k: here[k] for k in ("parents", "ownedByMe")}
    got, said = run(capsys, "preview")
    if got == 0 and "--confirm" in said:
        run(capsys, "apply", "--confirm", re.search(r"--confirm (\w+)", said)[1])
    assert len(touched(world)) == 1 and "a - b" in world.content[touched(world)[0][1]].text


def test_leaving_right_before_the_tabs_are_counted_keeps_the_sheet(
    world, home, capsys, monkeypatch
):
    put(world, texts("a — b"))
    review(world, home, capsys)
    fid, real = world.sheet, publish.Drive.why_outside
    before = len(used(world, fid))

    def look_at(self, meta, around=None):
        why = real(self, meta, around)
        if meta["id"] == fid and look_at.left:
            look_at.left -= 1
            if not look_at.left:
                world.metas[fid]["ownedByMe"] = False
        return why

    look_at.left = 1
    monkeypatch.setattr(publish.Drive, "why_outside", look_at)
    code, said = run(capsys, "review", "--give-up")
    assert code == 0 and "The Sheet was not moved to the trash: " in said
    assert len(used(world, fid)) == before and not world.metas[fid].get("trashed")


def test_no_answer_about_the_sheet_means_that_it_is_not_read(world, home, capsys):
    put(world, texts("a — b"))
    review(world, home, capsys)
    fid = world.sheet
    before = len(used(world, fid))
    world.fail["get", fid] = http_error(403, "domainPolicy")
    with pytest.raises(drive.HttpError):
        publish.stored(Drive(world, world, world, world), fid, "FINDINGS")
    assert len(used(world, fid)) == before


# --- links to the place -----------------------------------------------------------

EDIT = "https://docs.google.com/{}/d/{}/edit{}"
plain, odd = look("Georgia", 12), look("Papyrus", 12)


class WithHeadings(SimDoc):
    """Google gives each heading an ID."""

    def _paragraph(self, p):
        out = super()._paragraph(p)
        if p.kind.startswith("HEADING"):
            out["paragraph"]["paragraphStyle"]["headingId"] = f"h.{p.text.strip().lower()}"
        return out


def hyperlinks(google, fid):
    """The link of each cell, as Google holds it after all requests: {tab: {(row, column)}}."""
    names = {n: t for t, n in google.tabs[fid].items()}
    held = {t: {} for t in names.values()}
    for request in (r["updateCells"] for b in google.batches for r in b["requests"]
                    if "updateCells" in r):  # fmt: skip
        assert request["fields"] == "userEnteredFormat.textFormat.link"  # and no text
        at = request["start"]
        for r, row in enumerate(request["rows"], at["rowIndex"]):
            for c, cell in enumerate(row["values"], at["columnIndex"]):
                link = cell.get("userEnteredFormat", {}).get("textFormat", {}).get("link", {})
                held[names[at["sheetId"]]][r, c] = link.get("uri", "")
    return held


def report_of(world, capsys, home, rules):
    (home / "rules.toml").write_text(rules, "utf-8")
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0, said
    (made,) = world.made
    grid, held = world.grids[made["id"]], hyperlinks(world, made["id"])
    rows = [dict(zip(grid["FINDINGS"][0], r, strict=True)) for r in grid["FINDINGS"][1:]]
    for n, row in enumerate(rows, 1):
        links = held["FINDINGS"]
        row |= {"opens": links[n, 0], "place": links[n, 2]}
        assert links[n, 1] == "" and (n, 3) not in links
    return rows, grid, held


RULES = """
[[rule]]
feature = "font"
allowed = ["Georgia"]
[[rule]]
feature = "dash"
forbidden = ["em dash"]
use = "hyphen"
[[rule]]
feature = "name spacing"
allowed = []
"""


def place_of(rows, file, issue):
    (row,) = [r for r in rows if r["File"] == file and issue in r["Issue"]]
    return row


def test_the_location_opens_a_heading_or_tab_of_a_document(world, home, capsys):
    body = [Para.of(("Top — text", plain)), Para.of(("Part", plain), kind="HEADING_1"),
            Table([[[Para.of(("cell", odd))]]]),
            Para.of(("Rest", look("Courier New", 12)))]  # fmt: skip
    notes = [Para.of(("Foot", look("Impact", 12)))]
    tabs = [["One", {"": body, "footnote-1": notes}],
            ["Two", {"": [Para.of(("Other", look("Lobster", 12)))]}]]  # fmt: skip
    world.add("doc-with-headings", "Plan  x", WithHeadings(tabs=tabs))
    rows, _, _ = report_of(world, capsys, home, RULES)
    url = "https://example.test/doc-with-headings"

    def opens(issue):
        row = place_of(rows, "Plan  x", issue)
        assert row["opens"] == url
        return row["place"]

    at = "doc-with-headings"
    assert opens("Em dash") == EDIT.format("document", at, "?tab=t.0")  # above every heading
    assert opens("Papyrus") == EDIT.format("document", at, "?tab=t.0#heading=h.part")
    assert opens("Courier New") == EDIT.format("document", at, "?tab=t.0#heading=h.part")
    assert opens("Impact") == EDIT.format("document", at, "?tab=t.0")  # not below the heading
    assert opens("Lobster") == EDIT.format("document", at, "?tab=t.1")
    assert opens("spaces") == url  # a name has no place in the file


def test_the_location_opens_the_cell_or_the_tab_of_a_spreadsheet(world, home, capsys):
    cells = {(0, 0): Cell("Head"), (3, 27): Cell("x — y"), (4, 1): Cell("z", font="Papyrus")}
    book = SimBook({"First": {(0, 0): Cell("ok")}, "It's 2": cells}, rows=9, columns=30)
    world.add("book-with-two-tabs", "Log", book, mime=SHEET)
    rules = RULES + '[[rule]]\nfeature = "unused grid"\nforbidden = ["empty rows"]\n'
    rows, _, _ = report_of(world, capsys, home, rules)
    for issue, anchor in (("Em dash", "#gid=101&range=AB4"), ("Papyrus", "#gid=101&range=B5"),
                          ("mpty rows", "#gid=100")):  # fmt: skip
        row = place_of(rows, "Log", issue)
        assert row["opens"] == "https://example.test/book-with-two-tabs"
        assert row["place"] == EDIT.format("spreadsheets", "book-with-two-tabs", anchor)


def test_the_location_opens_the_slide(world, home, capsys):
    deck = SimDeck([[Para.of(("ok", plain))]], [[Para.of(("a — b", plain))]])
    world.add("deck-with-two-slides", "Talk", deck, mime=SLIDES)
    rows, _, _ = report_of(world, capsys, home, RULES)
    row = place_of(rows, "Talk", "Em dash")
    assert row["Location"].startswith("Slide 2")
    assert row["place"] == EDIT.format("presentation", "deck-with-two-slides", "#slide=id.slide-1")


def test_without_a_link_to_the_place_the_file_opens(world, home, capsys):
    """Office files, and a document that Google sent without the IDs of its tabs."""
    world.add("a-word-file-of-mine", "Old.docx", word("a — b"), mime=DOCX)  # fmt: skip

    class Bare(SimDoc):
        def _tab(self, *args):
            tab = super()._tab(*args)
            del tab["tabProperties"]["tabId"]
            return tab

    world.add("doc-without-tab-ids", "Bare", Bare(Para.of(("a — b", plain))))
    rows, _, _ = report_of(world, capsys, home, RULES)
    for name, fid in (("Old.docx", "a-word-file-of-mine"), ("Bare", "doc-without-tab-ids")):
        row = place_of(rows, name, "Em dash")
        assert row["place"] == row["opens"] == f"https://example.test/{fid}"


def word(text):
    made, out = docx.Document(), io.BytesIO()
    made.add_paragraph(text)
    made.save(out)
    return out.getvalue()


def test_the_report_looks_as_before_and_every_row_has_its_links(world, home, capsys):
    world.add("one-more-document", "Extra", SimDoc(Para.of(("a — b", odd))))
    rows, grid, held = report_of(world, capsys, home, RULES)
    assert list(grid)[:2] == ["FINDINGS", "FILES"] and len(grid) == 6
    assert grid["FINDINGS"][0] == ["File", "Issue", "Location", "Why flagged", "Suggested fix"]
    assert all(r["opens"] and r["place"] for r in rows) and len(rows) >= 2
    assert len(held["FILES"]) == len(grid["FILES"]) - 1 and all(held["FILES"].values())
    assert not any("#" in v or "?tab" in v for r in rows for k, v in r.items()
                   if k not in ("opens", "place") and "docs.google" in v)  # fmt: skip


def test_a_list_typed_by_hand_opens_where_it_starts(world, home, capsys):
    """Such a list is only known to be one at its end, and that can be below another heading."""
    body = [Para.of(("- one", plain)), Para.of(("- two", plain)),
            Para.of(("Next", plain), kind="HEADING_1")]  # fmt: skip
    world.add("doc-with-typed-list", "List", WithHeadings(*body))
    rules = RULES + '[[rule]]\nfeature = "typed bullet"\nallowed = []\n'
    rows, _, _ = report_of(world, capsys, home, rules)
    row = place_of(rows, "List", "typed by hand")
    assert row["place"] == EDIT.format("document", "doc-with-typed-list", "?tab=t.0")


def test_a_report_and_a_review_open_the_same_place(world, home, capsys):
    """The dash is in a cell, so there is one place for it in both."""
    book = SimBook({"First": {(0, 0): Cell("Head"), (2, 1): Cell("x — y")}}, rows=3, columns=2)
    world.add("book-for-both-ways", "Log", book, mime=SHEET)
    rows, _, _ = report_of(world, capsys, home, RULES)
    wanted = place_of(rows, "Log", "Em dash")["place"]
    world.batches.clear()
    run(capsys, "learn")
    assert run(capsys, "review", "book-for-both-ways")[0] == 0
    assert wanted in json.dumps(world.batches) and "range=B3" in wanted


# --- what was learned stays good ------------------------------------------------


def test_an_older_scan_is_read_again_and_the_baseline_stays(world, home, capsys, monkeypatch):
    put(world, texts("a — b"))
    with monkeypatch.context() as old:
        old.setattr(store, "PLACES_VERSION", 0)
        assert run(capsys, "learn")[0] == 0
    learned = saved(home)
    reads = len(world.reads("doc"))
    code, said = run(capsys, "check", "--all")
    assert code == 0 and saved(home) == learned, said
    assert len(world.reads("doc")) == 2 * reads
    run(capsys, "check", "--all")
    assert len(world.reads("doc")) == 2 * reads  # once is enough


def test_a_baseline_holds_no_links(world, home, capsys):
    put(world, texts("a — b"))
    run(capsys, "learn")
    assert "anchors" not in json.dumps(saved(home)[1])
