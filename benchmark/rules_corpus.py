"""Made-up Drives for the rules a person writes: every kind of rule, in every format.

This file must not import drivenorm. Each file is put together from values chosen here, so
what breaks a rule, and what the rule would have instead, is known without reading the file.

The key says three things about each value that a rule is about:
  - whether it breaks the rule that counts for this file, given its folder and its type
  - what the rules leave: one value (the remedy), several (a person has to choose), none
    (remove it) or nothing said (a rule that only forbids)
  - whether the tool can see it at all: not in rows beyond the limit or in unread files

Unlike the other sets, this one has no judgement in it: a rule is broken or it is not. So
it measures whether the rules are carried out, not how well deviations are guessed.
"""

# ruff: noqa: SIM905
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field

from benchmark.corpus import CUSTOM, FORMATS, MAX_ROWS, PICKER, SHEET, Drive

GOOGLE = ("Google Doc", "Google Sheet", "Google Slides")
DOCS, SHEETS = ("Google Doc", "Word"), ("Google Sheet", "Excel")
SLIDES = ("Google Slides", "PowerPoint")
ALL = tuple(FORMATS)
BLACK = "#000000"  # what text has when nobody chose a color, so every color rule allows it

# Which formats can show it.
FAMILIES = {
    "dash": ALL, "quotes": ALL, "arrow": ALL, "hidden character": ALL, "box symbol": ALL,
    "placeholder": ALL, "font": ALL, "text color": ALL,
    "body text size": DOCS, "line spacing": DOCS, "long heading": DOCS,
    "bullet": DOCS + SLIDES, "link color": DOCS + SLIDES, "highlight color": DOCS + SLIDES,
    "text size": SHEETS, "row height": SHEETS, "cell color": SHEETS, "error cell": SHEETS,
    "font of empty cells": SHEETS, "yes/no text": SHEETS, "import note": SHEETS,
    "conditional formatting color": SHEETS, "unused grid": ("Google Sheet",),
    "tab name": ("Google Doc",),
    "name separator": ALL, "name numbering": ALL, "dash in name": ALL,
    "name marker": ALL, "name spacing": ALL, "name style": ALL, "location": ALL,
    "name extension": GOOGLE,  # a Word file is supposed to end in .docx
}  # fmt: skip
# Every file has one of these, so there is always a value and it cannot be "none".
ALWAYS = {"font", "body text size", "line spacing", "text size", "row height", "tab name",
          "name style"}  # fmt: skip
COLORS = {"text color", "highlight color", "link color", "cell color",
          "conditional formatting color"}  # fmt: skip
NAMES = {f for f in FAMILIES if "name" in f and f != "tab name"}

TEXT = {
    "hyphen": "the {a} - the {b}", "en dash": "the {a} \u2013 the {b}",
    "em dash": "the {a}\u2014the {b}",
    "curly": "They said \u201c{a}\u201d first", "straight": 'They said "{a}" first',
    "typed ->": "{a} -> {b}", "typed =>": "{a} => {b}", "\u2192": "{a} \u2192 {b}",
    "\u21d2": "{a} \u21d2 {b}",
    "no-break space": "the\u00a0{a} here", "zero-width space": "the \u200b{a} here",
    "soft hyphen": "the {a}\u00ad{b}", "\u25a1": "\u25a1 {a}", "\u274f": "\u274f {a}",
    "[TBD]": "The {a} is [TBD]", "[TBI]": "The {a} is [TBI]", "[TBU]": "The {a} is [TBU]",
}  # fmt: skip
VALUES = {
    "dash": ("hyphen", "en dash", "em dash"),
    "quotes": ("curly", "straight"),
    "arrow": ("typed ->", "typed =>", "\u2192", "\u21d2"),
    "hidden character": ("no-break space", "zero-width space", "soft hyphen"),
    "box symbol": ("\u25a1", "\u274f"),
    "placeholder": ("[TBD]", "[TBI]", "[TBU]"),
    "long heading": ("over 200 characters",),
    "row height": ("20 px", "24 px", "28 px", "32 px"),
    "error cell": ("#REF!", "#N/A", "#DIV/0!"),
    "yes/no text": ("NO/YES", "X", "N/Y"),
    "import note": ("note from the Excel import",),
    "unused grid": ("empty rows", "empty columns"),
    "name separator": ("colon", "dash with spaces"),
    "name numbering": ("#1", "- 1", "(1)", "1"),
    "dash in name": ("hyphen", "en dash", "em dash"),
    "name extension": (".docx", ".xlsx", ".pptx"),
    "name marker": ("*",),
    "name spacing": ("extra spaces",),
    "name style": ("Category: Title", "Category - Title", "Title", "Title #1", "Title (1)"),
}
SETS = {
    "rules-development": {
        "nouns": "bridge river tent map rope lantern ridge valley ranger cabin".split(),
        "topics": "Trip Survey Camp Hike Storm".split(),
        "folders": ("Finance", "Notes", "Field"),
        "fonts": ("Georgia", "Lora", "Arial", "Verdana"),
        "sizes": ("10 pt", "11 pt", "12 pt", "14 pt"),
        "spacings": ("1", "1.15", "1.5", "2"),
        "bullets": ("\u25cf", "\u2022", "\u27a2"),
        "tabs": ("Tab 1", "Main", "Text"),
        "place": ("Permit*", "Permits"),
        "rounds": 1,
    },
    "rules-holdout": {
        "nouns": "sample buffer plate assay freezer culture enzyme gel réactif étude".split(),
        "topics": "Batch Assay Stock Essai Transfer".split(),
        "folders": ("Lab (old)", "Équipe", "QA"),
        "fonts": ("Merriweather", "Open Sans", "Times New Roman", "Courier New", "Calibri"),
        "sizes": ("9 pt", "10.5 pt", "11 pt", "13 pt"),
        "spacings": ("1", "1.25", "1.75", "2"),
        "bullets": ("\u25aa", "\u2013", "\u25c6", "\u25a0"),
        "tabs": ("Tab 1", "Résumé", "Body", "A"),
        "place": ("Order *", "Orders"),
        "rounds": 2,
    },
}  # fmt: skip
SCENARIOS = ("one allowed", "several allowed", "forbidden", "none allowed",
             "a folder allows another", "a folder forbids one", "two parts meet", "one type only",
             "exempt folder", "exempt check", "picker colors")  # fmt: skip


@dataclass
class Line:
    """One paragraph, or one row of a sheet."""

    text: str
    font: str
    size: float
    color: str = ""
    bullet: tuple[int, str] | None = None
    highlight: str = ""
    link: str = ""  # the color of the text when it is a link
    heading: bool = False
    spacing: float | None = None
    fill: str = ""


@dataclass
class Wrong:
    """One value that breaks a rule."""

    value: str
    wanted: list[str] | None  # what the rules leave. None: they do not say
    level: str
    scenario: str
    seen: bool = True  # False: beyond the row limit


@dataclass
class RuledFile:
    id: str
    name: str
    folder: str
    format: str
    paragraphs: list[Line]
    spacing: float
    tab: str = "Tab 1"
    answers: list[str] = field(default_factory=list)  # a column of yes and no
    errors: list[str] = field(default_factory=list)
    empty_fonts: list[str] = field(default_factory=list)
    conditional: list[str] = field(default_factory=list)
    spare_rows: int = 0
    spare_columns: int = 0
    note: str = ""
    numbers: bool = False
    error: bool = False
    unread: bool = False
    exempt: bool = False
    has: dict[str, list[str]] = field(default_factory=dict)  # family -> values in the file
    wrong: dict[str, list[Wrong]] = field(default_factory=dict)
    on_purpose: dict[str, list[str]] = field(default_factory=dict)  # values that are exempt

    @property
    def kind(self) -> str:
        return FORMATS[self.format]


@dataclass
class RuledSpec:
    name: str
    files: int


def build(which: str) -> list[Drive]:
    """Every family meets every scenario it can have, together with other families."""
    drives = []
    for turn in range(SETS[which]["rounds"]):
        for scenario in SCENARIOS:
            families = [f for f in FAMILIES if _can(scenario, f, SETS[which])]
            random.Random(f"{which}/{scenario}/{turn}").shuffle(families)
            for n in range(0, len(families), 5):
                name = f"{scenario}, {turn + 1}.{n // 5 + 1}"
                drives.append(_Builder(which, name, scenario, families[n : n + 5]).drive())
    return drives


def _values(family: str, words: dict) -> tuple[str, ...]:
    named = {"font": "fonts", "font of empty cells": "fonts", "body text size": "sizes",
             "text size": "sizes", "line spacing": "spacings", "tab name": "tabs"}  # fmt: skip
    if family in named:
        return words[named[family]]
    if family in COLORS:
        return (*PICKER, *CUSTOM)
    if family == "bullet":
        return tuple(f"level 1: {glyph}" for glyph in words["bullets"])
    return VALUES.get(family, ())


def _can(scenario: str, family: str, words: dict) -> bool:
    n = len(_values(family, words))
    if family == "location":
        return scenario in ("one allowed", "exempt folder", "exempt check")
    needed = {"one allowed": 2, "several allowed": 3, "a folder allows another": 2,
              "a folder forbids one": 2, "two parts meet": 3}  # fmt: skip
    if scenario == "none allowed":
        return family not in ALWAYS
    if scenario == "picker colors":
        return family in COLORS
    if family == "tab name" and scenario == "one type only":
        return False
    return n >= needed.get(scenario, 1)


class _Rule:
    """The rules for one family, and what they mean in each part of the Drive."""

    def __init__(self, family: str, scenario: str, values: tuple[str, ...], folder: str,
                 rng: random.Random) -> None:  # fmt: skip
        self.family, self.scenario, self.folder = family, scenario, folder
        self.values = rng.sample(values, len(values))
        self.level = rng.choice(("fix", "fix", "review"))
        self.kinds: tuple[str, ...] = tuple(sorted({FORMATS[f] for f in FAMILIES[family]}))
        self.lines: list[str] = []
        v = self.values
        always = [BLACK] if family == "text color" else []
        self.extra = always
        if scenario in ("one allowed", "exempt folder", "exempt check"):
            self.everywhere: list[str] | None = v[:1]
            self._write(allowed=v[:1] + always)
        elif scenario == "several allowed":
            self.everywhere = v[:2]
            self._write(allowed=v[:2] + always)
        elif scenario == "forbidden":
            self.everywhere, self.forbidden = None, v[:1]
            self._write(forbidden=v[:1])
        elif scenario == "none allowed":
            self.everywhere = []
            self._write(allowed=always)
        elif scenario == "a folder allows another":
            self.everywhere = v[:1]
            self._write(allowed=v[:1] + always)
            self._write(allowed=v[1:2] + always, path=folder)
        elif scenario == "a folder forbids one":
            self.everywhere = v[:2]
            self._write(allowed=v[:2] + always)
            self._write(forbidden=v[:1], path=folder)
        elif scenario == "two parts meet":
            self.everywhere = v[:3]
            self._write(allowed=v[:3] + always)
            self._write(forbidden=v[:1], path=folder)
            self._write(forbidden=v[1:2], path="*/2026")
        elif scenario == "one type only":
            self.kinds = (rng.choice(self.kinds),)
            self.everywhere = v[:1]
            self._write(allowed=v[:1] + always, kinds=self.kinds)
        elif scenario == "picker colors":
            self.everywhere = ["google palette"]
            self._write(allowed=["google palette"])

    def _write(self, path: str = "", **more: object) -> None:
        settings = {"feature": self.family, **more, "level": self.level}
        if path:
            settings["path"] = path
        self.lines += ["[[rule]]", *(f"{k} = {json.dumps(v, ensure_ascii=False)}"
                                     for k, v in settings.items()), ""]  # fmt: skip

    def left(self, folder: str) -> list[str] | None:
        """The values that this folder may have. None: all but the forbidden ones."""
        inside = folder == self.folder or folder.startswith(self.folder + "/")
        if self.scenario == "a folder allows another" and inside:
            return self.values[1:2]
        if self.scenario == "a folder forbids one" and inside:
            return self.values[1:2]
        if self.scenario == "two parts meet":
            out = {self.values[0]} if inside else set()
            out |= {self.values[1]} if folder.endswith("/2026") else set()
            return [v for v in self.values[:3] if v not in out]
        return self.everywhere

    def allows(self, value: str, folder: str) -> bool:
        left = self.left(folder)
        if left is None:
            return value not in self.forbidden
        return value in left or (left == ["google palette"] and value in PICKER)


class _Builder:
    def __init__(self, which: str, name: str, scenario: str, families: list[str]) -> None:
        self.random = r = random.Random(f"{which}/{name}/rules")
        self.words, self.name, self.scenario = SETS[which], name, scenario
        self.slug = f"{which[6:9]}-{scenario.replace(' ', '-')}-{name.split()[-1]}"
        self.folder = r.choice(self.words["folders"])
        self.families = families
        self.rules = {
            f: _Rule(f, scenario, _values(f, self.words), self.folder, r)
            for f in families if f != "location"
        }  # fmt: skip
        values = {f: _values(f, self.words) for f in FAMILIES}
        self.house = {f: r.choice(v) for f, v in values.items() if v}

    def drive(self) -> Drive:
        lines = [line for rule in self.rules.values() for line in rule.lines]
        if "location" in self.families:
            name, folder = self.words["place"]
            lines += ["[[place]]", f'name = "{name}"', f'folder = "{folder}"', ""]
        if self.scenario == "exempt folder":
            lines += ["[[exempt]]", f"path = {json.dumps(self.folder, ensure_ascii=False)}", ""]
        if self.scenario == "exempt check":
            lines += ["[[exempt]]", f"path = {json.dumps(self.folder, ensure_ascii=False)}",
                      f"features = {json.dumps(self.families)}", ""]  # fmt: skip
        files = [self._file(n, fmt) for n, fmt in enumerate(ALL * 5)]
        return Drive(RuledSpec(self.name, len(files)), "\n".join(lines), files)  # type: ignore[arg-type]

    def _sentence(self) -> str:
        r = self.random
        return f"the {r.choice(self.words['nouns'])} near the {r.choice(self.words['nouns'])}"

    def _choose(self, family: str, folder: str, kind: str) -> list[str]:
        """The values of one family that a file gets: right, wrong or both."""
        r, rule = self.random, self.rules[family]
        values = list(rule.values)
        right = [v for v in values if rule.allows(v, folder)]
        wrong = [v for v in values if not rule.allows(v, folder)]
        how = r.choices(("right", "wrong", "both"), (40, 35, 25))[0]
        one = family in NAMES | {"tab name", "yes/no text", "long heading", "import note"}
        if one and how == "both":
            how = "wrong"
        chosen = []
        if how != "right" and wrong:
            chosen.append(r.choice(wrong))
        if (how != "wrong" or not chosen) and right:
            chosen.append(r.choice(right))
        return chosen

    def _file(self, n: int, fmt: str) -> RuledFile:
        r, kind = self.random, FORMATS[fmt]
        folder = r.choice(
            (self.folder, self.folder, f"{self.folder}/2026", "Other/2026", "Other",
             self.words["folders"][(self.words["folders"].index(self.folder) + 1) % 3])
        )  # fmt: skip
        has: dict[str, list[str]] = {}
        for family in self.families:
            if fmt in FAMILIES[family] and family != "location":
                values = self._choose(family, folder, kind)
                if values:
                    has[family] = values
        name, shown = self._name(n, has)
        for family in NAMES & has.keys():
            del has[family]
        has |= {f: v for f, v in shown.items() if f in self.rules and fmt in FAMILIES[f]}

        def value(family: str) -> list[str]:
            return has.get(family) or [self.house[family]]

        size = "text size" if kind == SHEET else "body text size"
        fonts, sizes = value("font"), value(size)
        count = r.randint(4, 6)
        lines = [
            Line(self._sentence().capitalize(), fonts[k % len(fonts)],
                 float(sizes[k % len(sizes)].split()[0]))
            for k in range(count)
        ]  # fmt: skip

        def add(text: str, **look: object) -> None:
            k = len(lines)
            lines.append(Line(text, fonts[k % len(fonts)],
                              float(sizes[k % len(sizes)].split()[0]), **look))  # type: ignore[arg-type]  # fmt: skip

        nouns = self.words["nouns"]
        for family in ("dash", "quotes", "arrow", "hidden character", "box symbol", "placeholder"):
            for v in has.get(family, []):
                for _ in range(r.randint(1, 3)):
                    add(TEXT[v].format(a=r.choice(nouns), b=r.choice(nouns)))
        for text in ("a well-known two-part answer", "Due 2026-03-14, call 555-010-7788",
                     "It is 5' 5\" wide", "The change was -5 at first"):  # fmt: skip
            if r.random() < 0.3:  # looks like a deviation to a careless check
                add(text)
        for v in has.get("text color", []):
            add(self._sentence(), color=v)
        for v in has.get("highlight color", []):
            add(self._sentence(), highlight=v)
        for v in has.get("link color", []):
            add(self._sentence(), link=v)
        for v in has.get("cell color", []):
            add(self._sentence(), fill=v)
        for v in has.get("bullet", []):
            add(self._sentence(), bullet=(1, v.split()[-1]))
        if has.get("long heading"):
            add("A heading that goes on " + "and on " * 30 + "until it ends", heading=True)
        if "line spacing" in has or "row height" in has:
            spacings = has.get("line spacing") or has["row height"]
            for k, line in enumerate(lines):
                line.spacing = float(spacings[k % len(spacings)].split()[0])
        f = RuledFile(
            f"{self.slug}-{n:02}-file", name, folder, fmt, lines,
            float(self.house["row height" if kind == SHEET else "line spacing"].split()[0]),
            tab=value("tab name")[0], errors=has.get("error cell", []),
            empty_fonts=has.get("font of empty cells", []),
            conditional=has.get("conditional formatting color", []),
            note="Imported from Microsoft Excel" if has.get("import note") else "",
            unread=r.random() < 0.03, has=has,
        )  # fmt: skip
        if has.get("yes/no text"):
            f.answers = {"NO/YES": ["Yes", "No", "yes", "No"], "X": ["x", "X", "x"],
                         "N/Y": ["Y", "n", "Y"]}[has["yes/no text"][0]]  # fmt: skip
        f.spare_rows = 7 if "empty rows" in has.get("unused grid", []) else 0
        f.spare_columns = 3 if "empty columns" in has.get("unused grid", []) else 0
        self._key(f)
        if "location" in self.families and fmt in FAMILIES["location"]:
            self._place(f)
        if kind == SHEET and "unused grid" not in self.rules and r.random() < 0.15:
            self._beyond(f)
        return f

    def _name(self, n: int, has: dict[str, list[str]]) -> tuple[str, dict[str, list[str]]]:
        """A name with the wanted parts, and everything that it shows because of them."""
        r = self.random

        def one(family: str) -> str:
            return has.get(family, [""])[0]

        separator, number = one("name separator"), one("name numbering")
        dash = one("dash in name")
        style = one("name style")
        if style and not (separator or number or dash):
            separators = {"Category: Title": "colon", "Category - Title": "dash with spaces"}
            separator = separators.get(style, "")
            number = {"Title #1": "#1", "Title (1)": "(1)"}.get(style, "")
        if dash and separator != "colon":
            separator = "dash with spaces"
        elif separator == "dash with spaces":
            dash = "hyphen"
        elif separator == "colon":
            dash = ""
        title = r.choice(self.words["topics"])
        noun = r.choice(self.words["nouns"]).capitalize()
        between = {"": " ", "colon": ": "}.get(separator) or (
            f" {dict(zip(VALUES['dash in name'], '-–—', strict=True))[dash]} "
        )
        name = f"{title}{between}{noun}"
        numbered = {"#1": f" #{n + 1}", "- 1": f" - {n + 1}", "(1)": f" ({n + 1})",
                    "1": f" {n + 1}", "": ""}[number]  # fmt: skip
        name += numbered
        dashes = {dash} - {""} | ({"hyphen"} if number == "- 1" else set())
        if one("name marker"):
            name += "*"
        if one("name spacing"):
            name = name.replace(noun, " " + noun, 1)
        extension = one("name extension")
        name += extension
        look = {"": "Title", "colon": "Category: Title", "dash with spaces": "Category - Title"}
        shown = {
            "name separator": [separator] if separator else [],
            "name numbering": [number] if number else [],
            "dash in name": sorted(dashes),
            "name style": [f"{look[separator]} {number}".strip()],
            "name marker": ["*"] if one("name marker") else [],
            "name spacing": ["extra spaces"] if one("name spacing") else [],
            "name extension": [extension] if extension else [],
        }
        return name, {k: v for k, v in shown.items() if v}

    def _key(self, f: RuledFile) -> None:
        for family, values in f.has.items():
            rule = self.rules[family]
            if f.kind not in rule.kinds:
                continue
            wrong = [v for v in values if not rule.allows(v, f.folder)]
            inside = f.folder == self.folder or f.folder.startswith(self.folder + "/")
            if inside and self.scenario in ("exempt folder", "exempt check"):
                f.exempt = self.scenario == "exempt folder"
                f.on_purpose[family] = wrong
                continue
            left = rule.left(f.folder)
            extra = [] if left == ["google palette"] else rule.extra  # black is one of them
            wanted = None if left is None else sorted({*left, *extra})
            f.wrong[family] = [Wrong(v, wanted, rule.level, self.scenario) for v in wrong]

    def _place(self, f: RuledFile) -> None:
        """Half of these files get a name that has a folder of its own."""
        pattern, wanted = self.words["place"]
        inside = f.folder == self.folder or f.folder.startswith(self.folder + "/")
        if self.random.random() < 0.5 or any(name in self.rules for name in NAMES):
            return
        f.name = pattern.replace("*", " ").strip() + f" {self.words['topics'][0]}"
        if self.random.random() < 0.4 and not inside:
            f.folder = wanted
            f.has["location"] = [wanted]
        else:
            f.has["location"] = [f.folder]
            if inside and self.scenario != "one allowed":
                f.exempt = self.scenario == "exempt folder"
                f.on_purpose["location"] = [f.folder]
            else:
                f.wrong["location"] = [Wrong(f.folder, [wanted], "fix", self.scenario)]

    def _beyond(self, f: RuledFile) -> None:
        """A long sheet with something wrong in the rows that are not read."""
        rule = self.rules.get("placeholder")
        base = f.paragraphs[0]
        while len(f.paragraphs) < MAX_ROWS + 5:
            f.paragraphs.append(Line(self._sentence(), base.font, base.size, spacing=base.spacing))
        if rule and f.kind in rule.kinds and not f.exempt and "placeholder" not in f.on_purpose:
            bad = [v for v in rule.values if not rule.allows(v, f.folder)]
            new = [v for v in bad if v not in f.has.get("placeholder", [])]
            if new:
                text = TEXT[new[0]].format(a="end")
                f.paragraphs.append(Line(text, base.font, base.size, spacing=base.spacing))
                f.wrong.setdefault("placeholder", []).append(
                    Wrong(new[0], None, rule.level, self.scenario, seen=False)
                )
