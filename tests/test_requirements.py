"""Each requirement from finding to finished, and what it must leave alone.

Every case in WAYS goes through the same four tests: a file that keeps to the rule is not
mentioned, one that does not is found with exactly this proposal, an approved change is made
and checked and not proposed again, and a rejected one changes nothing and stays away.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import pytest

from drivenorm.colors import unresolved
from drivenorm.features import CONDITIONAL_DEFAULTS
from drivenorm.normalize.book import _without_import
from drivenorm.normalize.words import _renamed, replacements
from drivenorm.rules import RulesError, parse_rules
from drivenorm.wishes import understand
from tests.support import DOC, SHEET, SLIDES, run
from tests.test_files import RULES, home, world  # noqa: F401
from tests.test_normalize import BODY, apply, touched
from tests.workspace import Cell, Para, SimBook, SimDeck, SimDoc, Table, color, look

ODD = "the-file-to-look-at"
LINE = {"horizontalRule": {"textStyle": {}}}
HAND = "for you to do by hand"


def doc(*pieces, **more):
    return SimDoc(*(p if isinstance(p, Para) else Para.of((p, BODY)) for p in pieces), **more)


def sheet(cells, rows=12, columns=4, **more):
    """A tab without spare rows or columns, unless asked for."""
    return SimBook({"Log": cells}, rows=rows, columns=columns, **more)


def column(*texts, c=0, **more):
    return {(r, c): Cell(t, **more) for r, t in enumerate(texts)}


def grid(rows=3, columns=3):
    return {(r, c): Cell(f"{r}{c}") for r in range(rows) for c in range(columns)}


def tabs(*titles):
    return SimDoc(tabs=[[t, {"": [Para.of((f"In {n}", BODY))]}] for n, t in enumerate(titles)])


def titles(sim):
    return [t for t, _ in sim.tabs]


@dataclass
class Way:
    check: str
    rule: str
    good: Any
    bad: Any
    found: list  # (where, now, proposed)
    after: Any  # what to look at in the changed file
    result: Any
    mime: str = DOC
    name: str = "Day #50"
    good_name: str = "Day #50"
    keeps: Any = field(default=lambda sim: sim.text)


def first(sim):
    return sim.tabs[0][1][""][0] if isinstance(sim, SimDoc) else sim.slides[0][0][0]


def shades(key):
    """The colors of the first line's letters."""

    def look_up(sim):
        found = set()
        for c, style in first(sim).chars:
            if c != "\n":
                rgb = style[key]["color"]["rgbColor"]
                parts = [round(rgb.get(n, 0) * 255) for n in ("red", "green", "blue")]
                found.add("#{:02x}{:02x}{:02x}".format(*parts))
        return found

    return look_up


colored, marked = shades("foregroundColor"), shades("backgroundColor")


def listed(value):
    return (
        "[" + ", ".join(f'"{v}"' for v in value) + "]" if isinstance(value, list) else f'"{value}"'
    )


def rule(feature, **more):
    return "\n".join([f'feature = "{feature}"', *(f"{k} = {listed(v)}" for k, v in more.items())])


GREEN = {"forbidden": ["#00b050"], "use": "#34a853"}
WAYS = {
    "text color of a document": Way(
        "text color", rule("text color", **GREEN),
        lambda: SimDoc(Para.of(("Go", BODY | look(fg="#34a853")))),
        lambda: SimDoc(Para.of(("Go", BODY | look(fg="#00b050")))),
        [("paragraph 1 (“Go”)", "#00b050", "#34a853")], colored, {"#34a853"}),
    "text color of a slide": Way(
        "text color", rule("text color", **GREEN),
        lambda: SimDeck([[Para.of(("Go", look("Georgia", fg="#34a853")))]]),
        lambda: SimDeck([[Para.of(("Go", look("Georgia", fg="#00b050")))]]),
        [("slide 1, box 1, paragraph 1 (“Go”)", "#00b050", "#34a853")],
        colored, {"#34a853"}, SLIDES),
    "highlight": Way(
        "highlight color", rule("highlight color", allowed=["google palette"]),
        lambda: SimDoc(Para.of(("Go", BODY | look(bg="#ffff00")))),
        lambda: SimDoc(Para.of(("Go", BODY | look(bg="#fffe05")))),
        [("paragraph 1 (“Go”)", "#fffe05", "#ffff00")], marked, {"#ffff00"}),
    "cell color": Way(
        "cell color", rule("cell color", **GREEN),
        lambda: sheet(column("a", bg="#34a853")), lambda: sheet(column("a", bg="#00b050")),
        [("Log!A1 (“a”)", "#00b050", "#34a853")],
        lambda s: s.tabs["Log"][0, 0].bg, "#34a853", SHEET),
    "text color of a cell": Way(
        "text color", rule("text color", **GREEN),
        lambda: sheet(column("a", fg="#34a853")), lambda: sheet(column("a", fg="#00b050")),
        [("Log!A1 (“a”)", "#00b050", "#34a853")],
        lambda s: s.tabs["Log"][0, 0].fg, "#34a853", SHEET),
    "link color of a document": Way(
        "link color", rule("link color", allowed=["#1155cc"]),
        lambda: SimDoc(Para.of(("Go", BODY | look(fg="#1155cc", link="https://example.test/")))),
        lambda: SimDoc(Para.of(("Go", BODY | look(fg="#ff0000", link="https://example.test/")))),
        [("paragraph 1 (“Go”)", "#ff0000", "#1155cc")],
        lambda s: [st["link"]["url"] for _, st in first(s).chars[:2]],
        ["https://example.test/"] * 2),
    "link color of a cell": Way(
        "link color", rule("link color", allowed=["#1155cc"]),
        lambda: sheet(column("a", fg="#1155cc", more={"hyperlink": "https://example.test/"})),
        lambda: sheet(column("a", fg="#ff0000", more={"hyperlink": "https://example.test/"})),
        [("Log!A1 (“a”)", "#ff0000", "#1155cc")],
        lambda s: (s.tabs["Log"][0, 0].fg, s.tabs["Log"][0, 0].more["hyperlink"]),
        ("#1155cc", "https://example.test/"), SHEET),
    "no-break space": Way(
        "hidden character", rule("hidden character", allowed=[]),
        lambda: doc("One two"), lambda: doc("One\u00a0two"),
        [("paragraph 1", "One[no-break space]two", "One two")], lambda s: s.text, "One two\n",
        keeps=lambda s: 1),
    "zero-width space": Way(
        "hidden character", rule("hidden character", allowed=[]),
        lambda: doc("One two"), lambda: doc("On\u200be two"),
        [("paragraph 1", "On[zero-width space]e two", "One two")], lambda s: s.text, "One two\n",
        keeps=lambda s: 1),
    "font": Way(
        "font", rule("font", allowed=["Times New Roman"]),
        lambda: SimDoc(Para.of(("Go", look("Times New Roman", 12)))),
        lambda: SimDoc(Para.of(("Go", look("Cardo", 12)))),
        [("paragraph 1 (“Go”)", "Cardo", "Times New Roman")],
        lambda s: first(s).chars[0][1]["weightedFontFamily"]["fontFamily"], "Times New Roman"),
    "font of an empty cell": Way(
        "font of empty cells", rule("font of empty cells", allowed=["Times New Roman"]),
        lambda: sheet(column("a", None, "b", font="Times New Roman")),
        lambda: sheet({(0, 0): Cell("a"), (1, 0): Cell(font="Arimo"), (2, 0): Cell("b")}),
        [("Log!A2", "Arimo", "Times New Roman")],
        lambda s: s.tabs["Log"][1, 0].font, "Times New Roman", SHEET),
    "arrow": Way(
        "arrow", rule("arrow", forbidden=["typed ->"], use="→"),
        lambda: doc("Home → school"), lambda: doc("Home -> school"),
        [("paragraph 1", "Home -> school", "Home → school")], lambda s: s.text,
        "Home → school\n", keeps=lambda s: 1),
    "double arrow": Way(
        "arrow", rule("arrow", forbidden=["typed ==>"], use="⇒"),
        lambda: doc("Rain ⇒ mud"), lambda: doc("Rain ==> mud"),
        [("paragraph 1", "Rain ==> mud", "Rain ⇒ mud")], lambda s: s.text, "Rain ⇒ mud\n",
        keeps=lambda s: 1),
    "tab name": Way(
        "several tab names", rule("several tab names", allowed=["Tab 1"]),
        lambda: doc("One tab"), lambda: tabs("Start", "Tab 2"),
        [("tab 1 of 2", "Start", "Tab 1"), ("tab 2 of 2", "Tab 2", "")], titles,
        ["Tab 1", "Tab 2"]),
    "a line as a heading": Way(
        "heading without text", rule("heading without text", allowed=[]),
        lambda: doc(Para.of(("Title", BODY), kind="HEADING_1"), Para.of((LINE, {}))),
        lambda: doc(Para.of(("Title", BODY), kind="HEADING_1"),
                    Para.of((LINE, {}), kind="HEADING_1")),
        [("paragraph 2", "horizontal line, set as Heading 1",
          "horizontal line, set as Normal text")],
        lambda s: [p.kind for p in s.tabs[0][1][""]], ["HEADING_1", "NORMAL_TEXT"]),
    "checkboxes": Way(
        "yes/no text", rule("yes/no text", allowed=[]),
        lambda: sheet(column("Task", "Sweep", "Mop", "Dust")),
        lambda: sheet(column("Done", "X", None, "X", "X") | column(*"abcde", c=1)),
        [("Log!A2:A5", "3 cells say X", "checkboxes: X is a tick, nothing is none")],
        lambda s: [s.tabs["Log"][r, 0].more["dataValidation"]["condition"] for r in (1, 2)],
        [{"type": "BOOLEAN", "values": [{"userEnteredValue": "X"}]}] * 2, SHEET),
    "spare rows": Way(
        "unused grid", rule("unused grid", allowed=[]),
        lambda: sheet(grid(), 3, 3), lambda: sheet(grid(), 1000, 3),
        [("Log, row 4 to 1,000", "997 empty rows after the data",
          "deleted: the tab ends after 3")],
        lambda s: s.size["Log"], {"ROWS": 3, "COLUMNS": 3}, SHEET),
    "spare columns": Way(
        "unused grid", rule("unused grid", allowed=[]),
        lambda: sheet(grid(), 3, 3), lambda: sheet(grid(), 3, 26),
        [("Log, column D to Z", "23 empty columns after the data",
          "deleted: the tab ends after 3")],
        lambda s: s.size["Log"], {"ROWS": 3, "COLUMNS": 3}, SHEET),
    "row height": Way(
        "row height", rule("row height", allowed=["20 px", "21 px"]),
        lambda: sheet(grid(5), 5, 3), lambda: sheet(grid(5), 5, 3, heights={("Log", 1): 47}),
        [("Log, row 2", "47 px", "21 px")], lambda s: s.heights["Log", 1], 21, SHEET),
    "narrow column": Way(
        "narrow column", rule("narrow column", allowed=[]),
        lambda: sheet(column("Name", "a") | column("Place", "b", c=1)),
        lambda: sheet(column("Name", "a") | column("Date of the last inspection", "b", c=1)
                      | column("Who", c=2)),
        [("Log!B1", "100 px for “Date of the last inspection”", "about 175 px")],
        lambda s: (s.widths["Log", 0], s.widths["Log", 1]), (100, 175), SHEET),
    "import note": Way(
        "import note", rule("import note", allowed=[]),
        lambda: sheet(column("a", note="Ask Ada")),
        lambda: sheet(column("a", note="Ask Ada. Imported from Microsoft Excel: version 16.0 "
                                       "on 03/05/2019. Then ask Bo.")),
        [("Log!A1", "Ask Ada. Imported from Microsoft Excel: version 16.0 on 03/05/2019. "
          "Then ask Bo.", "Ask Ada. Then ask Bo.")],
        lambda s: s.tabs["Log"][0, 0].note, "Ask Ada. Then ask Bo.", SHEET),
    "numbering in a name": Way(
        "name numbering", rule("name numbering", forbidden=["- 1", "(1)"], use="#1"),
        lambda: doc("x"), lambda: doc("x"),
        [("", "Series - 7", "Series #7")], lambda s: None, None, name="Series - 7"),
    "separator in a name": Way(
        "name separator", rule("name separator", allowed=["colon"]),
        lambda: doc("x"), lambda: doc("x"),
        [("", "Exam - Unit 1", "Exam: Unit 1")], lambda s: None, None,
        name="Exam - Unit 1", good_name="Exam: Unit 1"),
    "tag in a name": Way(
        "name marker", rule("name marker", allowed=[]),
        lambda: doc("x"), lambda: doc("x"),
        [("", "Plan [TBD]", "Plan")], lambda s: None, None,
        name="Plan [TBD]", good_name="Plan"),
    "star in a name": Way(
        "name marker", rule("name marker", allowed=[]),
        lambda: doc("x"), lambda: doc("x"),
        [("", "Plan*", "Plan")], lambda s: None, None, name="Plan*", good_name="Plan"),
}  # fmt: skip


def seen(google, home, capsys, way, sim, name):  # noqa: F811
    google.add(ODD, name, sim, "folder-Notes", way.mime)
    text = RULES.partition("[[rule]]")[0] + f"\n[[rule]]\n{way.rule}\n"
    (home / "rules.toml").write_text(text, "utf-8")
    code, said = run(capsys, "learn")
    assert code == 0, said
    google.writes.clear()
    return again(google, capsys, way.check)


def again(google, capsys, check):
    code, said = run(capsys, "review", "--all", "--rules-only")
    assert code == 0, said
    if "There is nothing to propose" in said:
        return []
    assert touched(google) == []
    return [
        r for r in google.rows() if r["Check"] == check and r["File"] == google.metas[ODD]["name"]
    ]


def said_of(rows):
    return [(r["Where"], r["Now"], r["Proposed"]) for r in rows]


ways = pytest.mark.parametrize("way", WAYS.values(), ids=WAYS)


@ways
def test_what_keeps_to_the_rule_is_not_mentioned(world, home, capsys, way):  # noqa: F811
    assert seen(world, home, capsys, way, way.good(), way.good_name) == []


@ways
def test_what_breaks_it_is_found_with_this_proposal(world, home, capsys, way):  # noqa: F811
    assert said_of(seen(world, home, capsys, way, way.bad(), way.name)) == way.found


@ways
def test_approved_it_is_changed_and_checked(world, home, capsys, way):  # noqa: F811
    sim = way.bad()
    kept = way.keeps(sim)
    seen(world, home, capsys, way, sim, way.name)
    world.decide("Approved")
    world.decide("Rejected", Operation=HAND)
    code, said = apply(capsys)
    assert code == 0, said
    now = world.content[ODD]
    assert way.after(now) == way.result and way.keeps(now) == kept
    if way.name != way.good_name or way.name == "Series - 7":
        assert world.metas[ODD]["name"] == way.found[0][2]
    world.writes.clear()
    assert again(world, capsys, way.check) == []


@ways
def test_rejected_it_stays_and_is_not_proposed_again(world, home, capsys, way):  # noqa: F811
    seen(world, home, capsys, way, way.bad(), way.name)
    held = repr(world.content[ODD].__dict__)
    world.decide("Rejected")
    code, said = apply(capsys)
    assert code == 0, said
    assert touched(world) == [] and repr(world.content[ODD].__dict__) == held
    assert world.metas[ODD]["name"] == way.name
    assert again(world, capsys, way.check) == []


# --- what only a person can do, or what is to be left alone ----------------------------------


def look_at(google, home, capsys, check, text, sim, mime=DOC, name="Day #50"):  # noqa: F811
    way = Way(check, text, None, None, [], None, None, mime)
    return seen(google, home, capsys, way, sim, name)


NONE = {
    "a list": lambda: doc(Para.of(("One", BODY), bullet=0)),
    "one hyphen": lambda: doc("- said nobody ever"),
    "a sum": lambda: doc("- 4 and 5", "+ 6"),
    "a product": lambda: doc("3 · 4"),
    "words between": lambda: doc("- one", "and then", "- two"),
}
TYPED = {
    "dots": (lambda: doc("• one"), ["•"]),
    "a check mark twice": (lambda: doc("✓ one", "✓ two"), ["✓"]),
    "the letter o": (lambda: doc("o one", "o two"), ["o"]),
    "hyphens": (lambda: doc("- one", "- two", "* three"), ["*", "-"]),
}


@pytest.mark.parametrize("sim", NONE.values(), ids=NONE)
def test_what_is_no_typed_bullet(world, home, capsys, sim):  # noqa: F811
    assert not look_at(world, home, capsys, "typed bullet", rule("typed bullet", allowed=[]), sim())


@pytest.mark.parametrize("sim, symbols", TYPED.values(), ids=TYPED)
def test_typed_bullets_are_for_the_person(world, home, capsys, sim, symbols):  # noqa: F811
    text = rule("typed bullet", allowed=[])
    rows = look_at(world, home, capsys, "typed bullet", text, sim())
    assert sorted({r["Now"][0] for r in rows}) == symbols
    assert {(r["Operation"], r["Proposed"]) for r in rows} == {(HAND, "")}


def test_slides_have_the_same_check_for_bullets(world, home, capsys):  # noqa: F811
    deck = SimDeck([[Para.of(("• one", look("Georgia")))]])
    text = rule("typed bullet", allowed=[])
    (row,) = look_at(world, home, capsys, "typed bullet", text, deck, SLIDES)
    assert row["Now"] == "• one"


SEPARATORS = {
    "a border": (lambda: doc(Para.of(("", BODY), border=True)), "border of an empty line"),
    "a border under a title": (
        lambda: doc(Para.of(("Title", BODY), border=True)), "border under or over text"),
    "an empty table": (
        lambda: SimDoc(Para.of(("x", BODY)), Table([[[Para.of("")]]]), Para.of("")), "empty table"),
    "typed": (lambda: doc("* * * * *"), "typed line"),
}  # fmt: skip


@pytest.mark.parametrize("sim, value", SEPARATORS.values(), ids=SEPARATORS)
def test_what_looks_like_a_line_and_is_none(world, home, capsys, sim, value):  # noqa: F811
    (row,) = look_at(world, home, capsys, "separator", rule("separator", allowed=[]), sim())
    assert row["Now"].startswith(value) and row["Operation"] == HAND
    assert "Insert > Horizontal line" in row["Please note"]


REAL = {
    "a real line": lambda: doc("x", Para.of((LINE, {}))),
    "a table with words": lambda: SimDoc(Table([[[Para.of("a")], [Para.of("")]]]), Para.of("")),
    "a table to fill in": lambda: SimDoc(
        Table([[[Para.of("")]], [[Para.of("")]]]), Para.of("")),
    "a row to fill in": lambda: SimDoc(
        Table([[[Para.of("")], [Para.of("")]]]), Para.of("")),
    "a place to sign": lambda: doc("______________"),
    "a table with a picture": lambda: SimDoc(
        Table([[[Para.of(({"inlineObjectElement": {"inlineObjectId": "i"}}, {}))]]]), Para.of("")),
    "two hyphens": lambda: doc("--"),
}  # fmt: skip


@pytest.mark.parametrize("sim", REAL.values(), ids=REAL)
def test_what_is_no_false_line(world, home, capsys, sim):  # noqa: F811
    assert not look_at(world, home, capsys, "separator", rule("separator", allowed=[]), sim())


def test_other_headings_without_words(world, home, capsys):  # noqa: F811
    picture = {"inlineObjectElement": {"inlineObjectId": "i"}}
    sim = doc(
        Para.of(("A heading that is long and says a lot of things", BODY), kind="HEADING_1"),
        Para.of("", kind="HEADING_2"), Para.of((picture, {}), kind="HEADING_3"),
        Para.of("-----", kind="HEADING_4"), Para.of(({"equation": {}}, {}), kind="HEADING_1"),
    )  # fmt: skip
    text = rule("heading without text", allowed=[])
    rows = look_at(world, home, capsys, "heading without text", text, sim)
    assert [(r["Now"], r["Proposed"]) for r in rows] == [
        ("empty, set as Heading 2", "empty, set as Normal text"),
        ("picture, set as Heading 3", "picture, set as Normal text"),
        ("typed line, set as Heading 4", ""),
    ]


@pytest.mark.parametrize("pieces", [("  ",), ({"horizontalRule": {}}, " ")])
def test_a_heading_with_only_spaces_is_for_the_person(world, home, capsys, pieces):  # noqa: F811
    named = {"NORMAL_TEXT": look("Georgia", 12), "HEADING_1": look("Georgia", 20)}
    sim = SimDoc(Para.of(*pieces, kind="HEADING_1"), Para.of(("Go", BODY)), named=named)
    text = rule("heading without text", allowed=[])
    (row,) = look_at(world, home, capsys, "heading without text", text, sim)
    assert row["Operation"] == HAND and "its spaces would change" in row["Please note"]


@pytest.mark.parametrize("names", [("Start", "Tab 1"), ("Tab 1", "Notes"), ("A", "A")])
def test_no_two_tabs_get_the_same_name(world, home, capsys, names):  # noqa: F811
    text = rule("several tab names", allowed=["Tab 1"])
    rows = look_at(world, home, capsys, "several tab names", text, tabs(*names))
    assert len(rows) == sum(n != "Tab 1" for n in names)
    world.decide("Approved")
    world.decide("Rejected", Operation=HAND)
    assert apply(capsys)[0] == 0
    after = titles(world.content[ODD])
    assert after.count("Tab 1") == 1 and len(after) == 2


ARROWS = "\n[[rule]]\n".join([
    rule("arrow", forbidden=["typed ->"], use="→"), rule("arrow", forbidden=["typed ==>"], use="⇒"),
    rule("arrow", forbidden=["typed =>", "typed <-"])])  # fmt: skip


@pytest.mark.parametrize("text, proposed", [
    ("Go -> there ==> now", ["Go → there ==> now", "Go -> there ⇒ now"]),
    ("Go => there", [""]),          # it can stand for either
    ("p->next = q", [""]),          # code
    ("f: A -> B", [""]),            # mathematics
    ("∀x (P -> Q)", [""]),
    ("a <- b", [""]),
    ("items.map(x => x + 1)", [""]),
    ("def f(a: int) -> str:", [""]),
    ("SELECT data -> 'name'", [""]),
    ("<!-- hidden -> here", [""]),
    ("5 >= 4 and <!-- x", []),
])  # fmt: skip
def test_arrows_in_code_and_formulas_wait_for_the_person(
    world, home, capsys, text, proposed):  # noqa: F811 # fmt: skip
    rows = look_at(world, home, capsys, "arrow", ARROWS, doc(text))
    assert [r["Proposed"] for r in rows] == proposed


@pytest.mark.parametrize("text, proposed", [
    ("Vraiment\u00a0? «\u00a0oui\u00a0»", None),  # French writes it so
    ("10\u00a0000 et 1\u202f234\u202f567 €, 20\u00a0°C, ‹\u00a0a\u00a0›", None),
    ("a\u00a0b", "a b"),
    ("\u200f(123)", ""),                         # it can turn the brackets around
    ("\u00a0\u00a0\u00a0indented", ""),
    ("می\u200cخواهم", None),                       # Persian needs it
    ("👩\u200d🔬", None),                          # one emoji
    ("a\u2003b", "a b"), ("a\u200eb", "ab"),
    ("lost \ufffd letter", ""),
])  # fmt: skip
def test_characters_that_are_there_for_a_reason(
    world, home, capsys, text, proposed):  # noqa: F811 # fmt: skip
    said = rule("hidden character", allowed=[])
    rows = look_at(world, home, capsys, "hidden character", said, doc(text))
    assert {r["Proposed"] for r in rows} == (set() if proposed is None else {proposed})


THEME = {"ACCENT1": "#4472c4", "TEXT": "#1f1f1f"}


def themed(where, kind):
    path = {"text": {"textFormat": {"foregroundColorStyle": {"themeColor": kind}}},
            "fill": {"backgroundColorStyle": {"themeColor": kind}}}[where]  # fmt: skip
    return Cell("a", more={"userEnteredFormat": path})


@pytest.mark.parametrize("cell, said", [
    (themed("fill", "ACCENT1"), "#4472c4"),
    (themed("text", "TEXT"), "#1f1f1f"),              # looks black, and is not
    (themed("text", "ACCENT5"), "not defined"),
    (Cell("a"), None),                                # nothing was set, so nothing is unclear
    (Cell("a", fg="#123456"), None),                  # a custom color, which is another check
])  # fmt: skip
def test_theme_colors_that_are_not_of_google(world, home, capsys, cell, said):  # noqa: F811
    text = rule("unresolved color", allowed=[])
    book = sheet({(0, 0): cell}, theme=THEME)
    rows = look_at(world, home, capsys, "unresolved color", text, book, SHEET)
    assert len(rows) == (said is not None)
    assert all(said in r["Now"] and r["Operation"] == HAND for r in rows)


@pytest.mark.parametrize("nothing", [{}, {"color": {}}])
def test_a_text_color_set_to_nothing(world, home, capsys, nothing):  # noqa: F811
    black = {"NORMAL_TEXT": look("Georgia", 12, fg="#000000")}
    sim = SimDoc(Para.of(("Go", BODY | {"foregroundColor": nothing})), Para.of(("ok", BODY)),
                 named=black)  # fmt: skip
    rows = look_at(
        world, home, capsys, "unresolved color", rule("unresolved color", allowed=[]), sim
    )
    assert [r["Now"] for r in rows] == ["text color set to nothing (“Go”)"]


def test_the_color_of_a_bullet_has_its_own_check(world, home, capsys):  # noqa: F811
    sim = SimDoc(Para.of(("Go", BODY | look(fg="#00b050")), bullet=0))
    rows = look_at(world, home, capsys, "bullet color", rule("bullet color", **GREEN), sim)
    assert [(r["Now"], r["Operation"]) for r in rows] == [("#00b050 (“Go”)", HAND)]


def test_colors_of_conditional_formatting_are_named_and_never_touched(
    world, home, capsys):  # noqa: F811 # fmt: skip
    def style(value):
        return {"rgbColor": color(value)["rgbColor"]}

    rules = [
        {"booleanRule": {"condition": {"type": "BLANK"}, "format": {
            "backgroundColorStyle": style("#ffc7ce"),
            "textFormat": {"foregroundColorStyle": style("#9c0006")}}}},
        {"gradientRule": {"minpoint": {"colorStyle": style("#57bb8a")},
                          "maxpoint": {"colorStyle": style("#63be7b")}}},
        {"booleanRule": {"condition": {"type": "BLANK"}, "format": {
            "backgroundColorStyle": style("#b7e1cd")}}},
    ]  # fmt: skip
    colors = ["google palette", *sorted(CONDITIONAL_DEFAULTS)]
    text = rule("conditional formatting color", allowed=colors)
    book = sheet({(0, 0): Cell("a")}, conditionalFormats=rules)
    check = "conditional formatting color"
    rows = look_at(world, home, capsys, check, text, book, SHEET)
    assert sorted(r["Now"][:7] for r in rows) == ["#63be7b", "#9c0006", "#ffc7ce"]
    assert {r["Operation"] for r in rows} == {HAND}
    assert all("Keep the rule" in r["Please note"] for r in rows)


@pytest.mark.parametrize("cell, now", [
    (Cell("#REF!"), "#REF!"),
    (Cell("#DIV/0!", typed=True), "#DIV/0!"),
    (Cell("ERROR", typed=True), "ERROR"),
    (Cell("The ERROR was mine"), None),
])  # fmt: skip
def test_errors_are_shown_and_never_cleared(world, home, capsys, cell, now):  # noqa: F811
    book = sheet({(0, 0): cell})
    rows = look_at(world, home, capsys, "error cell", rule("error cell", allowed=[]), book, SHEET)
    assert len(rows) == (now is not None)
    assert all(now in r["Now"] and r["Operation"] == HAND and not r["Proposed"] for r in rows)


BOX = {"dataValidation": {"condition": {"type": "BOOLEAN"}}}
LIST = {"dataValidation": {"condition": {"type": "ONE_OF_LIST"}}}


@pytest.mark.parametrize("cells, why", [
    (column("Ok", "Yes", "No", "Yes"), None),
    (column("Ok", True, False, True), None),
    (column("Ok", "TRUE", "FALSE", "TRUE"), "something else"),
    (column("Ok", "+", "-", "+"), "something else"),
    (column("Ok", "x", "X", "x"), "no single word"),
    (column("X", "x", "x", "x"), "nothing above"),
    (column("x", "x", "x"), "nothing above"),
    (column("Ok", "yes", None, "no", "yes"), "neither yes nor no"),
    (column("Ok", "n", "n", "n"), "no single word"),
    (column("Ok", "x", "x", "x", more=LIST), "a list of choices"),
    (column("Ok", "x") | {(2, 0): Cell(lambda b: "x", formula="=A2"), (3, 0): Cell("x")},
     "a formula"),
])  # fmt: skip
def test_which_columns_can_become_checkboxes(world, home, capsys, cells, why):  # noqa: F811
    text = rule("yes/no text", allowed=[])
    (row,) = look_at(world, home, capsys, "yes/no text", text, sheet(cells), SHEET)
    if why:
        assert why in row["Please note"] and row["Operation"] == HAND
        return
    assert row["Proposed"].startswith("checkboxes")
    before = world.content[ODD].text
    world.decide("Approved")
    code, said = apply(capsys)
    assert code == 0, said
    assert world.content[ODD].text == before


@pytest.mark.parametrize("cells", [
    column("Ok", "yes", "maybe", "no"), column("Sum", "-", "-", "-"), column("Ok", "x", "x"),
    column("Ok", True, True, True, more=BOX), column("A", "1", "0", "1"),
])  # fmt: skip
def test_columns_that_are_no_answers(world, home, capsys, cells):  # noqa: F811
    text = rule("yes/no text", allowed=[])
    assert not look_at(world, home, capsys, "yes/no text", text, sheet(cells), SHEET)


def area(**more):
    return {"sheetId": 100, **more}


def formula(text, at=(0, 1)):
    return {at: Cell(lambda b: 3, formula=text)}


KEPT = {
    "protected": (grid(), {"protectedRanges": [{"range": area(startRowIndex=5)}]}, "protected"),
    "a filter view": (grid(), {"filterViews": [{"range": area(endRowIndex=9)}]}, "filter view"),
    "a named range": (grid(), {"named": [{"name": "All", "range": area(endRowIndex=9)}]}, "All"),
    "a chart": (grid(), {"charts": [{"chartId": 1}]}, "chart"),
    "a formula names it": (grid() | formula("=SUM(A1:A9)"), {}, "Log!B1"),
    "a formula in text": (grid() | formula('=INDIRECT("A9")'), {}, "Log!B1"),
    "a count of rows": (grid() | formula("=ROWS(A:A)"), {}, "Log!B1"),
    "an open area": (grid() | formula("=COUNTBLANK(A2:A)"), {}, "Log!B1"),
    "a place in a column": (grid() | formula("=INDEX(a:a,15)"), {}, "Log!B1"),
    "small letters": (grid() | formula("=log!a9"), {}, "Log!B1"),
    "a formula that fills cells": (
        grid() | formula('=ARRAYFORMULA(IF(A1:A3="","",1))'),
        {},
        "for its results",
    ),
    "a rule for a cell": (
        grid()
        | {
            (0, 0): Cell(
                "a",
                more={
                    "dataValidation": {
                        "condition": {
                            "type": "CUSTOM_FORMULA",
                            "values": [{"userEnteredValue": "=COUNTIF(A$1:A$9,A1)=1"}],
                        }
                    }
                },
            )
        },
        {},
        "the rule for Log!A1",
    ),
    "a pivot table": (
        grid() | {(0, 0): Cell("a", more={"pivotTable": {"source": area()}})},
        {},
        "pivot table",
    ),
    "a color pattern": (grid(), {"bandedRanges": [{"range": area(endRowIndex=12)}]}, "pattern"),
    "a group": (grid(), {"rowGroups": [{"range": {"startIndex": 2, "endIndex": 9}}]}, "a group"),
    "merged cells": (grid(), {"merges": [area(endRowIndex=12, endColumnIndex=1)]}, "merged"),
    "a color": (grid() | {(11, 0): Cell(bg="#ff0000")}, {}, "have a color"),
}


@pytest.mark.parametrize("cells, more, why", KEPT.values(), ids=KEPT)
def test_spare_rows_that_something_needs(world, home, capsys, cells, more, why):  # noqa: F811
    text = rule("unused grid", allowed=[])
    book = sheet(cells, 12, 3, **more)
    (row,) = look_at(world, home, capsys, "unused grid", text, book, SHEET)
    assert row["Operation"] == HAND and why in row["Please note"]


@pytest.mark.parametrize("cells, more, left", [
    (grid() | formula('=IF(A1="","","")', (5, 0)), {}, 6),       # it shows nothing, and is used
    ({(0, 0): Cell("a"), (8, 0): Cell("b")}, {}, 9),             # the gap in between stays
    (grid() | {(6, 0): Cell(note="Ask Ada")}, {}, 7),
    (grid() | formula("=SUM(A:A)"), {}, 3),                      # a whole column shrinks along
    (grid() | formula("=LOG10(A1)+A2"), {}, 3),                  # a function, not cell LOG10
    (grid(), {"rowGroups": [{"range": {"startIndex": 1, "endIndex": 2}}]}, 3),
    (grid(), {"grid": {"frozenRowCount": 3}}, 4),                # one has to stay that moves
    (grid(), {"merges": [area(startRowIndex=1, endRowIndex=5, startColumnIndex=0,
                              endColumnIndex=1)]}, 5),
])  # fmt: skip
def test_how_many_rows_stay(world, home, capsys, cells, more, left):  # noqa: F811
    text = rule("unused grid", allowed=[])
    look_at(world, home, capsys, "unused grid", text, sheet(cells, 20, 3, **more), SHEET)
    before = world.content[ODD].text
    world.decide("Approved")
    code, said = apply(capsys)
    assert code == 0, said
    assert world.content[ODD].size["Log"]["ROWS"] == left and world.content[ODD].text == before


def test_a_formula_that_gives_something_else_afterwards_is_no_success(
    world, home, capsys):  # noqa: F811 # fmt: skip
    """Whatever the reason: the results are compared too."""
    cells = grid() | {(0, 1): Cell(lambda b: b.size["Log"]["ROWS"], formula="=SUM(A:A)")}
    text = rule("unused grid", allowed=[])
    look_at(world, home, capsys, "unused grid", text, sheet(cells, 20, 3), SHEET)
    world.decide("Approved")
    code, said = apply(capsys)
    assert code == 1 and "the result of a formula changed (Log!B1)" in said


def test_a_tab_that_was_filled_in_the_meantime_keeps_its_rows(world, home, capsys):  # noqa: F811
    text = rule("unused grid", allowed=[])
    look_at(world, home, capsys, "unused grid", text, sheet(grid(), 20, 3), SHEET)
    world.decide("Approved")
    world.edit(ODD, lambda b: b.tabs["Log"].update({(15, 0): Cell("new")}))
    assert apply(capsys)[0] == 1
    assert world.content[ODD].shows("Log", (15, 0)) == "new"
    assert touched(world) == []


HEIGHTS = rule("row height", allowed=["20 px", "21 px"])


@pytest.mark.parametrize("heights, proposed", [
    ({r: 20 for r in range(6)} | {1: 47}, "20 px"),
    ({1: 47}, "21 px"),
    (dict.fromkeys(range(6), 47), ""),              # no row shows what is normal here
    ({0: 20, 1: 20, 2: 47, 3: 21, 4: 21, 5: 47}, ""),
])  # fmt: skip
def test_the_normal_height_is_that_of_the_tab(
    world, home, capsys, heights, proposed):  # noqa: F811 # fmt: skip
    book = sheet(grid(6), 6, 3, heights={("Log", r): h for r, h in heights.items()})
    rows = look_at(world, home, capsys, "row height", HEIGHTS, book, SHEET)
    assert {r["Proposed"] for r in rows} == {proposed}


@pytest.mark.parametrize("cells", [
    column("Some long title of the whole tab", "a", "b"),        # no headings: one filled cell
    column("Name", "a") | column(2025, 7, c=1),                  # numbers are no headings
    column("Name") | column("Date of the last inspection", c=1),  # nothing below them
])  # fmt: skip
def test_columns_that_have_no_heading_to_cut(world, home, capsys, cells):  # noqa: F811
    text = rule("narrow column", allowed=[])
    assert not look_at(world, home, capsys, "narrow column", text, sheet(cells), SHEET)


def test_real_comments_of_an_import_are_for_the_person(world, home, capsys):  # noqa: F811
    world.said[ODD] = [
        {"id": "1", "content": "Imported from Microsoft Excel: version 16 on 1/2/2020.\nSure?",
         "quotedFileContent": {"value": "Total"}},
        {"id": "3", "content": "Imported from Microsoft Excel", "resolved": True},
        {"id": "2", "content": "Are you sure?"}]  # fmt: skip
    text = rule("import comment", allowed=[])
    book = sheet(column("a", "b"))
    (row,) = look_at(world, home, capsys, "import comment", text, book, SHEET)
    assert row["Operation"] == HAND and "replies" in row["Please note"]


@pytest.mark.parametrize("note", [
    "Imported from Microsoft Excel by hand, which took a week",
    "This list was imported from Microsoft Excel on 3/4. Check it.",
    "Not imported from Microsoft Excel.",
    "Imported from Microsoft Excel on 3/4/2026, 555-1234",
    "Imported from Microsoft Excel version Ada",
])  # fmt: skip
def test_a_note_that_is_not_clear_is_for_the_person(world, home, capsys, note):  # noqa: F811
    text = rule("import note", allowed=[])
    book = sheet(column("a", note=note))
    (row,) = look_at(world, home, capsys, "import note", text, book, SHEET)
    assert row["Operation"] == HAND and world.content[ODD].tabs["Log"][0, 0].note == note


def test_lines_of_a_note_stay_lines():
    note = "Ask Ada. Imported from Microsoft Excel on 3/4/2026 10:15 AM.\nCall Bob"
    assert _without_import(note) == "Ask Ada.\nCall Bob"
    assert _without_import("One\nImported from Microsoft Excel: version 16.\nTwo") == "One\nTwo"


# --- names, without a rule of their own -------------------------------------------------------


@pytest.mark.parametrize(
    "name, mark",
    [("Plan [TBD]", "[TBD]"), ("Plan (TBI)", "(TBI)"), ("Plan*", "*"), ("Copy of Plan", "copy of")],
)
def test_unusual_marks_in_names_are_found_without_a_rule(world, home, capsys, name, mark):  # noqa: F811
    for n in range(20):
        world.add(f"another-file-no-{n}", f"Note {chr(65 + n)}", doc("x"), "folder-Notes")
    world.add(ODD, name, doc("x"), "folder-Notes")
    (home / "rules.toml").write_text("", "utf-8")
    assert run(capsys, "learn")[0] == 0
    _, said = run(capsys, "check", "--all")
    assert mark in said and name in said


def test_marks_that_are_common_here_are_no_finding(world, home, capsys):  # noqa: F811
    for n in range(20):
        world.add(f"another-file-no-{n}", f"Note {chr(65 + n)}*", doc("x"), "folder-Notes")
    (home / "rules.toml").write_text("", "utf-8")
    run(capsys, "learn")
    assert "[review] name marker" not in run(capsys, "check", "--all")[1]


def test_a_plain_number_is_not_taken_for_a_series(world, home, capsys):  # noqa: F811
    text = rule("name numbering", forbidden=["- 1", "(1)"], use="#1")
    assert not look_at(world, home, capsys, "name numbering", text, doc("x"), name="Boeing 737")


@pytest.mark.parametrize("name, value, new", [
    ("Plan [TBD]", "[TBD]", "Plan"), ("[draft] Plan.docx", "[draft]", "Plan.docx"),
    ("Notes – 3 *", "*", "Notes – 3"), ("Notes(3)*", "*", "Notes(3)"),
    ("[C*] Notes*", "*", "[C*] Notes"),
    ("Smith (USA)", "(USA)", None), ("[Acme] Contract", "[Acme]", None),
    ("Sagittarius A*", "*", None), ("__init__", "_", None),
])  # fmt: skip
def test_only_a_mark_goes_and_the_rest_of_the_name_stays(name, value, new):
    assert _renamed(name, "name marker", value, "") == new


@pytest.mark.parametrize("text", ["A <- B", "A <-> B", "x <- c(1,2)"])
def test_an_arrow_is_never_turned_around(text):
    for value in ("typed <-", "typed <->"):
        assert replacements("arrow", value, "→", text)[0] == []


def test_a_long_paragraph_takes_no_long_time():
    start = time.perf_counter()
    assert len(replacements("arrow", "typed ->", "→", "go -> on " * 5000)[0]) == 5000
    replacements("dash", "em dash", "hyphen", "a—" * 20000)
    assert time.perf_counter() - start < 5


def test_the_theme_of_slides_has_two_names_for_a_color():
    scheme = {"DARK1": "#000000", "LIGHT2": "#123456"}
    assert unresolved({"themeColor": "TEXT1"}, scheme, "text") == ""
    assert "#123456" in unresolved({"themeColor": "BACKGROUND2"}, scheme, "fill")


# --- rules ------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    rule("font", allowed=["Arial"], use="Lora"),
    rule("font", forbidden=["Lora"], use="Lora"),
    rule("font", allowed=["Arial"]) + "\n[[rule]]\n" + rule("font", allowed=["Lora"]),
    rule("separator", allowed=[], use="a line"),
])  # fmt: skip
def test_rules_that_contradict_themselves_are_refused(world, home, capsys, text):  # noqa: F811
    (home / "rules.toml").write_text(f"[[rule]]\n{text}\n", "utf-8")
    code, said = run(capsys, "learn")
    assert code != 0 and "Traceback" not in said


def test_handouts_keep_their_fonts(world, home, capsys):  # noqa: F811
    world.folder("Handouts")
    text = rule("font", allowed=["Times New Roman"]) + (
        '\n[[exempt]]\npath = "Handouts/*"\nfeatures = ["font"]'
    )
    sim = SimDoc(Para.of(("Go", look("Cardo", 12))))
    world.add("handout-of-a-school", "Reading", sim, "folder-Handouts")
    rows = look_at(world, home, capsys, "font", text, SimDoc(Para.of(("Go", look("Cardo", 12)))))
    assert len(rows) == 1 and "Reading" not in {r["File"] for r in world.rows()}


def test_an_unusual_font_comes_before_a_common_one(world, home, capsys):  # noqa: F811
    world.add("a-file-with-cardo", "Day #60", SimDoc(Para.of(("Go", look("Cardo", 12)))),
              "folder-Notes")  # fmt: skip
    text = rule("font", allowed=["Times New Roman"])
    look_at(world, home, capsys, "font", text, SimDoc(Para.of(("Go", BODY))))
    fonts = [r["Now"] for r in world.rows() if r["Check"] == "font"]
    assert fonts[0] == "Cardo" and set(fonts[1:]) == {"Georgia"}


def test_the_rule_for_a_folder_says_what_to_use_there(world, home, capsys):  # noqa: F811
    text = "\n[[rule]]\n".join([
        rule("dash", path="Notes", forbidden=["em dash"], use="en dash"),
        rule("dash", forbidden=["em dash"], use="hyphen")])  # fmt: skip
    (row,) = look_at(world, home, capsys, "dash", text, doc("a — b"))
    assert row["Proposed"] == "a – b"


@pytest.mark.parametrize("line, use", [
    ("Replace en dash with em dash", ["em dash"]), ("Replace em dash with en dash", ["en dash"]),
    ("Replace Arial with Georgia", ["Georgia"]), ("Replace ==> with →", ["→"]),
    ("Replace => with ⇒", ["⇒"]), ('Rename tab "Tab 1" to "Notes"', ["Notes"]),
])  # fmt: skip
def test_what_was_named_in_plain_words_is_used(line, use):
    result = understand(line)
    assert not result.unknown and sorted({r.use for r in result.rules.rules}) == use


def test_a_tab_named_in_plain_words_is_the_only_one_meant():
    rules = understand('Rename tab "Tab 1" to "Notes"').rules.rules
    assert {r.forbidden for r in rules} == {("Tab 1",)} and all(r.allowed is None for r in rules)


def test_duplicate_rows_are_not_empty_rows():
    assert understand("Delete duplicate rows").unknown


@pytest.mark.parametrize("day", ["2025-99-99", "2025-02-30", "soon"])
def test_learn_since_is_a_day_that_exists(day):
    with pytest.raises(RulesError, match="learn_since"):
        parse_rules(f'[settings]\nlearn_since = "{day}"\n')
