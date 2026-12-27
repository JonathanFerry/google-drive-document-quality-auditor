"""The edits themselves, on many made-up files.

What each file has to become is worked out by the tool before it writes. What it really
becomes is worked out by tests/workspace.py, which knows nothing of that. They have to
agree for every file, and the normal check has to agree that the finding is gone.
"""

from __future__ import annotations

import copy
import random

import pytest

from drivenorm.facts import FileFacts
from drivenorm.normalize.book import Book, rectangles
from drivenorm.normalize.models import Deck, Doc, Edit, clashes, shifted
from drivenorm.readers import gdoc, gsheet, gslides
from tests.workspace import Cell, Para, SimBook, SimDeck, SimDoc, Table, look

SEEDS = range(60)
WORDS = [
    "plain words", "one — two", "a–b", "3–5 mg", "closed—shut", "😀 — 👍🏽", "-", "—", "e.g. -5",
    'he said "yes"', "don't", "“curly”", "it’s", "no\u00a0break", "zero\u200bwidth", "a → b",
    "x -> y", "☐ task", "\u00adsoft", "long " * 30, "é — ü", "— start", "end —", "a — b — c",
]  # fmt: skip
FONTS, SIZES = ["Georgia", "Arial", "Lato", None], [11, 12, 9.5, None]
COLORS, KINDS = ["#ff0000", "#00ff00", "#123456", None], ["NORMAL_TEXT", "HEADING_1", "HEADING_2"]
NOTHING = ("no color set", "one of several")
WANTED = {
    "dash": "hyphen", "quotes": "straight", "arrow": "→", "box symbol": "☑", "font": "Georgia",
    "hidden character": "", "body text size": "12 pt", "text size": "12 pt",
    "line spacing": "1.15", "text color": "#000000", "highlight color": "", "link color": "",
    "cell color": "", "row height": "40 px", "font of empty cells": "Georgia",
    "tab name": "Renamed", "import note": "",
}  # fmt: skip


def style(r):
    return look(r.choice(FONTS), r.choice(SIZES), r.choice(COLORS), r.choice(COLORS),
                r.choice(["https://example.test", None, None, None]), r.random() < 0.2)  # fmt: skip


def para(r, **more):
    pieces = [(r.choice(WORDS), style(r)) for _ in range(r.randint(1, 4))]
    if r.random() < 0.2 and "deck" not in more:
        pieces.insert(1, ({"inlineObjectElement": {"inlineObjectId": "picture"}}, {}))
    more.pop("deck", None)
    return Para.of(*pieces, **more)


def table(r, **more):
    return Table([[[para(r, **more)] for _ in range(2)] for _ in range(2)])


def random_doc(r):
    def body():
        blocks = [para(r, kind=r.choice(KINDS), spacing=r.choice([None, 100, 115, 150]),
                       bullet=r.choice([None, None, 0, 1])) for _ in range(5)]  # fmt: skip
        return [*blocks, table(r), para(r)]

    tabs = [["First", {"": body(), "header-h": [para(r)], "footnote-f": [para(r)]}]]
    if r.random() < 0.4:
        tabs.append(["Second", {"": body()}])
    named = {"NORMAL_TEXT": look("Georgia", 12), "HEADING_1": look("Lato", 20, "#123456")}
    return SimDoc(tabs=tabs, named=named)


def random_deck(r):
    return SimDeck(*[[[para(r, deck=1, bullet=r.choice([None, 0])) for _ in range(3)],
                      table(r, deck=1)] for _ in range(2)])  # fmt: skip


def random_book(r):
    def cell():
        return Cell(r.choice([*WORDS, 12, 3.5, True, "", None, "#REF!"]), r.choice(FONTS),
                    r.choice([10, 12, None]), r.choice(COLORS), r.choice(COLORS),
                    r.choice(["", "", "Imported from Excel", "Imported\nand mine"]))  # fmt: skip

    tabs = {t: {(y, x): cell() for y in range(9) for x in range(4) if r.random() < 0.8}
            for t in ("One", "It's two")}  # fmt: skip
    return SimBook(tabs, heights={("One", 2): 30, ("One", 3): 30, ("It's two", 5): 50})


def doc_facts(sim):
    return gdoc.read(sim.json(), FileFacts("", "", "doc", "Google Doc"))


def deck_facts(sim):
    return gslides.read(sim.json(), FileFacts("", "", "slide", "Google Slides"))


def book_facts(sim):
    data = {t: sim.data(t) for t in sim.tabs}
    return gsheet.read(sim.book(), data, FileFacts("", "", "sheet", "Google Sheet"), 5000)


def the_book(sim):
    return Book(sim.book(), {t: sim.data(t) | {"rowsRead": sim.size[t]["ROWS"]} for t in sim.tabs})


CASES = {
    "doc": (random_doc, doc_facts, lambda s: Doc(s.json())),
    "deck": (random_deck, deck_facts, lambda s: Deck(s.json())),
    "book": (random_book, book_facts, the_book),
}


def write(sim, model, edits):
    sim.batch({"requests": model.requests(edits),
               "writeControl": {"requiredRevisionId": model.revision}})  # fmt: skip


def deviations(facts):
    return [(check, value) for check, values in facts.counts.items() for value in values
            if check in WANTED and value not in (WANTED[check], *NOTHING)]  # fmt: skip


@pytest.mark.parametrize("kind", CASES)
@pytest.mark.parametrize("seed", SEEDS)
def test_a_file_becomes_exactly_what_was_worked_out(kind, seed):
    make, facts_of, model_of = CASES[kind]
    r = random.Random(f"{kind} {seed}")
    sim = make(r)
    model = model_of(sim)
    todo = [d for d in deviations(facts_of(sim)) if r.random() < 0.7]
    owned = []
    by_hand = set()
    for n, (check, value) in enumerate(todo):
        spots = model.spots(check, value, WANTED[check])
        assert spots, (check, value)  # whatever the check reports is found again
        for i, spot in enumerate(spots):
            assert spot.reason or spot.edits
            if spot.reason:
                by_hand.add((check, value))
            owned += [(f"{n}.{i}", e) for e in spot.edits]
    bad = clashes(owned)
    by_hand |= {todo[int(o.split(".")[0])] for o in bad}
    edits = [e for o, e in owned if o not in bad]
    if not edits:
        return
    assert model.holds(edits)
    expected = model.expected(edits)
    write(sim, model, edits)
    after = model_of(sim)
    assert after.fingerprint == expected
    left = set(deviations(facts_of(sim)))
    assert left & (set(todo) - by_hand) == set()


@pytest.mark.parametrize("kind", CASES)
@pytest.mark.parametrize("seed", range(40))
def test_two_rounds_give_the_same_as_one(kind, seed):
    """The second change was proposed before the first was made, and is moved along."""
    make, facts_of, model_of = CASES[kind]
    r = random.Random(f"{kind} two {seed}")
    sim = make(r)
    model = model_of(sim)
    changes = [spot.edits for check, value in deviations(facts_of(sim))
               for spot in model.spots(check, value, WANTED[check]) if spot.edits]  # fmt: skip
    r.shuffle(changes)
    for first, second in list(zip(changes[::2], changes[1::2], strict=False))[:5]:
        if clashes([("a", e) for e in first] + [("b", e) for e in second]):
            continue
        both, one = copy.deepcopy(sim), copy.deepcopy(sim)
        write(one, model, first)
        middle = model_of(one)
        moved = shifted(second, first)
        if moved is None or not middle.holds(moved):
            continue
        write(one, middle, moved)
        write(both, model, [*first, *second])
        assert model_of(one).fingerprint == model_of(both).fingerprint


def test_the_fingerprint_notices_every_other_change():
    r = random.Random("notice")
    for _ in range(80):
        sim = random_doc(r)
        before = Doc(sim.json()).fingerprint
        p = r.choice([p for _, parts in sim.tabs for s in parts.values()
                      for p in sim.paragraphs(s)])  # fmt: skip
        n = r.randrange(len(p.chars) - 1)
        what = r.choice(["letter", "bold", "gone", "kind", "bullet", "spacing", "italic"])
        if what == "letter" and isinstance(p.chars[n][0], str):
            p.chars[n][0] = "¤"
        elif what in ("bold", "italic"):
            p.chars[n][1][what] = not p.chars[n][1].get(what)
        elif what == "kind":
            p.kind = "HEADING_3"
        elif what == "bullet":
            p.bullet = 2
        elif what == "spacing":
            p.spacing = 333
        else:
            del p.chars[n]
        assert Doc(sim.json()).fingerprint != before, what


def test_the_fingerprint_of_a_spreadsheet_notices_every_other_change():
    def book():
        first = Cell("a", "Lato", 10, "#ff0000", "#00ff00", "note")
        last = Cell(lambda b: 7, formula="=A2+2")
        return SimBook({"One": {(0, 0): first, (1, 0): Cell(5), (2, 0): last}})

    before = the_book(book()).fingerprint
    assert the_book(book()).fingerprint == before
    for key, value in {"value": "b", "font": "Arial", "size": 11, "fg": "#ff0001", "bg": None,
                       "note": ""}.items():  # fmt: skip
        sim = book()
        setattr(sim.tabs["One"][0, 0], key, value)
        assert the_book(sim).fingerprint != before, key
    sim = book()
    sim.tabs["One"][2, 0].formula = "=A2+3"
    assert the_book(sim).fingerprint != before
    sim = book()
    sim.size["One"]["COLUMNS"] += 1
    sim.widths["One", 6] = 100
    assert the_book(sim).fingerprint != before


def test_links_keep_their_text_whole():
    link = look("Georgia", 12, link="https://example.test")
    doc = Doc(SimDoc(Para.of("see ", ("this—that", link), " — ", ("page", link))).json())
    spots = doc.spots("dash", "em dash", "hyphen")
    # The one inside the link can be replaced. The one between two links stands apart.
    assert [s.then for s in spots if s.edits] == ["see this - that — page"] or spots[0].edits


def test_text_that_is_not_to_be_touched():
    fits = SimDeck([[Para.of("one — two")]], autofit={"box-0-0": "TEXT_AUTOFIT"})
    (spot,) = Deck(fits.json()).spots("dash", "em dash", "hyphen")
    assert not spot.edits and "fits the text" in spot.reason
    doc = Doc(SimDoc(Para.of("one — two"), suggestion=True).json())
    (spot,) = doc.spots("dash", "em dash", "hyphen")
    assert not spot.edits and "suggested" in spot.reason
    assert Doc({"body": {}}).blocked


@pytest.mark.parametrize("cell, why", [
    (Cell(lambda _: "a — b", formula='="a — b"'), "formula"),
    (Cell("a — b", more={"dataValidation": {"condition": {"type": "ONE_OF_LIST"}}}), "list"),
    (Cell("a — b", more={"hyperlink": "https://example.test"}), "link"),
])  # fmt: skip
def test_cells_that_are_not_to_be_touched(cell, why):
    (spot,) = the_book(SimBook({"T": {(0, 0): cell}})).spots("dash", "em dash", "hyphen")
    assert not spot.edits and why in spot.reason


def test_formatted_pieces_of_a_cell_stay_where_they_are():
    runs = [{"format": {}}, {"startIndex": 6, "format": {"bold": True}}]
    sim = SimBook({"T": {(0, 0): Cell("a—b — bold", more={"textFormatRuns": runs})}})
    model = the_book(sim)
    spots = model.spots("dash", "em dash", "hyphen")
    assert [s.where for s in spots] == ["T!A1, place 1 of 2", "T!A1, place 2 of 2"]
    edits = [e for s in spots for e in s.edits]
    write(sim, model, edits)
    cell = sim.tabs["T"][0, 0]
    assert cell.value == "a - b - bold"
    assert cell.more["textFormatRuns"][1]["startIndex"] == 8
    assert the_book(sim).fingerprint == model.expected(edits)


def test_rows_that_need_their_height_are_not_made_lower():
    sim = SimBook({"T": {(1, 0): Cell("two\nlines"), (2, 0): Cell("one")}},
                  heights={("T", 1): 60, ("T", 2): 60})  # fmt: skip
    low, tall = the_book(sim).spots("row height", "60 px", "21 px")
    assert len(low.edits) == 1 and "row 3" in low.where
    assert not tall.edits and "row 2" in tall.where


def test_areas_hold_the_chosen_cells_and_no_others():
    r = random.Random(5)
    for _ in range(200):
        cells = {("t", y, x) for y in range(8) for x in range(6) if r.random() < 0.6}
        areas = rectangles(cells)
        inside = [("t", y, x) for _, top, left, bottom, right in areas
                  for y in range(top, bottom + 1) for x in range(left, right + 1)]  # fmt: skip
        assert len(inside) == len(set(inside)) and set(inside) == cells


def test_edits_in_each_others_way():
    a, b = Edit("text", "x", 1, 4, "", ""), Edit("text", "x", 3, 5, "", "")
    assert clashes([("a", a), ("b", b)]) == {"a", "b"}
    assert clashes([("a", a), ("b", b._replace(at="y"))]) == set()
    assert clashes([("a", a), ("b", b._replace(what="font"))]) == set()
    assert shifted([b], [a]) is None
