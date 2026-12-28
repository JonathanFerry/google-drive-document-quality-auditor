"""Made-up Drives that are less tidy than those of corpus.py. Must not import drivenorm.

What is different from corpus.py:
  - Docs, Sheets and Slides of one owner can each have a style of their own, so what holds for
    one type of file need not hold for another.
  - Folders can have a style of their own, in any property. Others hold a bit of everything.
  - Every property has cases that look odd on purpose, not only the font and the quotes.
  - One mistake can be common: 12% to 25% of the files make it.
  - The owner's rules are about several properties, not only quotes.
  - The Drives are drawn from ranges by a seed, not picked by hand.

The answer key is what was planted, as in corpus.py: a departure from the house style that
counts for that file is a mistake, unless it is there on purpose. It knows nothing about what
the tool can or can't see, so a file that Google does not give has no units, and a mistake that
the tool has no way to notice counts as missed.
"""

# ruff: noqa: SIM905
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field

from benchmark.corpus import (
    CUSTOM,
    DASHES,
    EXTENSION,
    FORMATS,
    HEIGHTS,
    MAX_ROWS,
    NUMBERINGS,
    PICKER,
    PROPERTIES,
    QUOTES,
    SHEET,
    SPACINGS,
    Drive,
    File,
    Paragraph,
)

WORDS = {
    "mixed-development": {
        "nouns": "kettle stove apron ladle oven basil tray grater pantry sieve".split(),
        "verbs": "boils cools rests burns needs salt drips simmers".split(),
        "topics": "Soup Bread Menu Stew Salad Roast Party Budget".split(),
        "categories": ("Recipe", "Receipt", "Plan"),
        "fonts": ("Georgia", "Arial", "Lora", "Verdana", "Roboto", "Cambria"),
        "sizes": (10, 11, 12, 14),
        "bullets": ("●○■", "•◦▪", "➢✓❖", "–•○"),
    },
    "mixed-holdout": {
        "nouns": "violin score stage choir cello répétition organ tuner lobby drum".split(),
        "verbs": "plays fades opens closes echoes waits stops sonne".split(),
        "topics": "Concert Tour Rehearsal Program Chœur Season Audition Archive2".split(),
        "categories": ("Contract", "Setlist", "Quote", "Rider"),
        "fonts": ("Merriweather", "Calibri", "Open Sans", "Times New Roman", "Garamond", "Inter"),
        "sizes": (9, 10.5, 11, 13),
        "bullets": ("▪▫●", "◆◇■", "•○▪", "★☆●"),
    },
}  # fmt: skip
STYLES = ("font", "size", "dash", "quotes", "bullets", "spacing", "height")
# What a rule of the owner can be about here, with the name of the tool's check.
RULED = {"quotes": "quotes", "dash": "dash", "font": "font", "hidden": "hidden character",
         "placeholder": "placeholder"}  # fmt: skip
LETTER_FONTS = ("Comic Sans MS", "Oswald", "Pacifico")
ON_PURPOSE = {
    "font": "a letter in its own font", "size": "a poster in large type",
    "dash": "a quotation with its own dash", "quotes": "straight quotes in code",
    "bullets": "a checklist with its own marks", "spacing": "a form with its own spacing",
    "color": "a brand color", "hidden": "a no-break space before a unit",
    "placeholder": "a template that is meant to have it", "error": "an error that is explained",
    "location": "filed with its project", "name": "a name that others gave it",
}  # fmt: skip


@dataclass(frozen=True)
class MixedSpec:
    name: str
    files: int
    mistakes: float  # share of files that get a property wrong
    on_purpose: float  # share of files that depart from it deliberately
    systematic: bool  # everyone makes the same mistake
    types_differ: bool  # Docs, Sheets and Slides have styles of their own
    own_folders: int  # folders with a style of their own
    common: str  # a property that many files get wrong
    common_share: float
    rules: tuple[str, ...]
    archive: bool
    templates: bool
    unread: float
    formats: tuple[int, ...]
    rule: str = ""  # corpus.py has one


@dataclass
class MixedFile(File):
    ruled: set[str] = field(default_factory=set)  # properties that a rule decides in this file


def specs(which: str, seed: str, drives: int) -> list[MixedSpec]:
    r = random.Random(f"{which}/{seed}/specs")
    out = []
    for n in range(drives):
        low, high = r.choices(((6, 11), (12, 29), (30, 60), (61, 130)), (15, 30, 35, 20))[0]
        common = r.choice((*STYLES[:5], "spacing", "hidden", "placeholder"))
        out.append(MixedSpec(
            f"{n + 1:02}", r.randint(low, high), round(r.uniform(0.02, 0.10), 3),
            round(r.uniform(0.0, 0.025), 3), r.random() < 0.3, r.random() < 0.5,
            r.choices((0, 1, 2), (55, 30, 15))[0], common if r.random() < 0.25 else "",
            round(r.uniform(0.12, 0.25), 3),
            tuple(sorted(r.sample(sorted(RULED), r.randint(1, 3)))) if r.random() < 0.35 else (),
            r.random() < 0.15, r.random() < 0.3,
            round(r.uniform(0.02, 0.08), 3) if r.random() < 0.12 else 0.0,
            r.choice(((45, 25, 14, 8, 5, 3), (60, 15, 8, 10, 5, 2), (25, 50, 10, 5, 8, 2),
                      (30, 25, 30, 5, 4, 6))),
        ))  # fmt: skip
    return out


def build(which: str, seed: str, drives: int) -> list[Drive]:
    return [_Builder(which, seed, spec).drive() for spec in specs(which, seed, drives)]


class _Builder:
    def __init__(self, which: str, seed: str, spec: MixedSpec) -> None:
        self.random = r = random.Random(f"{which}/{seed}/{spec.name}")
        self.spec, self.words, self.slug = spec, WORDS[which], f"{which[6:9]}-{spec.name}"
        self.choices: dict[str, tuple] = {
            "font": self.words["fonts"], "size": self.words["sizes"], "dash": tuple(DASHES),
            "quotes": tuple(QUOTES), "bullets": self.words["bullets"], "spacing": SPACINGS,
            "height": HEIGHTS,
        }  # fmt: skip
        shared = {what: r.choice(self.choices[what]) for what in STYLES}
        self.house = {kind: dict(shared) for kind in ("doc", "sheet", "slide")}
        if spec.types_differ:
            for kind in ("sheet", "slide"):
                for what in r.sample(STYLES[:5], r.randint(1, 3)):
                    self.house[kind][what] = self._other(what, shared[what])
        self.numbering = r.choice(NUMBERINGS)
        topics = list(self.words["topics"])
        r.shuffle(topics)
        self.topics = topics[: max(2, min(len(topics), spec.files // 7))]
        # Most files are in a few folders.
        self.weights = [1 / (n + 1) for n in range(len(self.topics))]
        self.own: dict[str, dict[str, object]] = {}
        for folder in r.sample(self.topics, min(spec.own_folders, len(self.topics) - 1)):
            self.own[folder] = {
                what: self._other(what, shared[what])
                for what in r.sample(STYLES[:6], r.randint(1, 2))
            }
        self.jumble = r.choice(self.topics) if r.random() < 0.3 else ""  # names of all sorts
        self.habit = {
            (kind, what): self._other(what, self.house[kind][what])
            for kind in self.house for what in STYLES
        }  # fmt: skip
        self.other_numbering = r.choice([n for n in NUMBERINGS if n != self.numbering])
        self.right = {}
        for what in spec.rules:
            if what in ("quotes", "dash", "font"):
                usual = shared[what]
                self.right[what] = usual if r.random() < 0.7 else self._other(what, usual)

    def _other(self, what: str, than: object) -> object:
        return self.random.choice([c for c in self.choices[what] if c != than])

    def drive(self) -> Drive:
        files = [self._file(n) for n in range(self.spec.files)]
        lines = []
        for what in self.spec.rules:
            allowed = [self.right[what]] if what in self.right else []
            lines += ["[[rule]]", f'feature = "{RULED[what]}"',
                      f"allowed = {json.dumps(allowed, ensure_ascii=False)}", ""]  # fmt: skip
        if self.spec.archive:
            lines += ["[[exempt]]", 'path = "Old/*"', ""]
        return Drive(self.spec, "\n".join(lines), files)  # type: ignore[arg-type]

    def _sentence(self) -> str:
        r, w = self.random, self.words
        return f"the {r.choice(w['nouns'])} {r.choice(w['verbs'])}"

    def _file(self, n: int) -> MixedFile:
        r, spec = self.random, self.spec
        fmt = r.choices(list(FORMATS), weights=spec.formats)[0]
        kind = FORMATS[fmt]
        planted: dict[str, str] = {}
        purpose: dict[str, str] = {}

        # Name and place
        topic = r.choices(self.topics, self.weights)[0]
        folder, title = topic, topic
        in_archive = spec.archive and r.random() < 0.12
        in_templates = spec.templates and not in_archive and r.random() < 0.08
        if r.random() < 0.3:
            category = r.choice(self.words["categories"])
            folder, title = f"{category}s", f"{category}: {topic}"
        own = self.own.get(folder, {})

        def departs(what: str) -> str:
            """ "mistake", "purpose" or "": does this file depart from the style, and why?"""
            if what not in PROPERTIES[kind]:
                return ""
            share = spec.common_share if what == spec.common else spec.mistakes
            dice = r.random()
            if dice < share:
                planted[what] = "a common mistake" if what == spec.common else "all through"
                return "mistake"
            if dice < share + spec.on_purpose:
                purpose[what] = ON_PURPOSE[what]
                return "purpose"
            return ""

        numbering = self.numbering
        how = departs("name")
        name = f"{title} {(self.other_numbering if how == 'mistake' else numbering).format(n + 1)}"
        if how == "mistake":
            planted["name"] = "another numbering"
        elif how == "purpose" or topic == self.jumble == folder:
            name = f"{title}{r.choice((' ', ': ', ' of the '))}{r.choice(self.words['nouns'])} {n}x"
            purpose["name"] = purpose.get("name", "a folder with names of all sorts")
        if in_archive:
            folder = "Old"
        elif in_templates:
            folder = "Templates"
            purpose["location"] = "in the folder of templates"
        elif ":" in title:
            how = departs("location")
            if how:
                folder = topic
                planted |= {"location": "in another folder"} if how == "mistake" else {}
        name += EXTENSION.get(fmt, "")

        # Look
        style = self.house[kind] | {k: v for k, v in own.items() if not in_archive}
        for what in own:
            if what in PROPERTIES[kind] and style[what] != self.house[kind][what]:
                purpose[what] = "a folder with its own style"
        look: dict[str, object] = {}
        slip: dict[str, object] = {}

        def choose(what: str, key: str = "") -> None:
            key = key or what
            how = departs(what)
            look[key] = style[key]
            if not how:
                return
            wrong = self.habit[kind, key] if spec.systematic else self._other(key, style[key])
            if wrong == style[key]:  # the habit of the owner is what this folder wants
                wrong = self._other(key, style[key])
            if how == "purpose":
                look[key] = r.choice(LETTER_FONTS) if what == "font" else wrong
            elif what in ("font", "size") and r.random() < 0.5:
                slip[what], planted[what] = wrong, "in one paragraph"
            else:
                look[key] = wrong
            if how == "mistake":
                purpose.pop(what, None)

        for what in ("font", "size", "dash", "quotes", "bullets"):
            choose(what)
        choose("spacing", "height" if kind == SHEET else "spacing")

        # Text
        font, size = str(look["font"]), float(look["size"])  # type: ignore[arg-type]
        long_sheet = kind == SHEET and r.random() < 0.1
        count = MAX_ROWS + 20 if long_sheet else r.randint(5, 10)
        lines = [self._sentence().capitalize() + "." for _ in range(count)]
        extra: list[str] = []  # put among the rows that are read
        shows = {"font", "size", "spacing", "hidden", "placeholder", "name", "error"}
        if ":" in title:
            shows.add("location")
        if r.random() < 0.75:
            shows.add("dash")
            one = "dash" in planted and r.random() < 0.5
            for k in range(3):
                used = style["dash"] if one and k else look["dash"]
                extra.append(f"{self._sentence()}{DASHES[str(used)]}{self._sentence()}.")
            if one:
                planted["dash"] = "one among several right ones"
        if r.random() < 0.75:
            shows.add("quotes")
            left, right = QUOTES[str(look["quotes"])]
            extra += [f"They said {left}{self._sentence()}{right} today." for _ in range(2)]
        how = departs("hidden")
        if how == "mistake":
            extra.append(self._sentence().replace(" ", r.choice("\u00a0\u200b"), 1) + ".")
        elif how:
            extra.append(f"It weighs {r.randint(2, 90)}\u00a0kg.")
        how = departs("placeholder")
        if in_templates:
            planted.pop("placeholder", None)
            purpose["placeholder"] = how = "in the folder of templates"
        if how:
            extra.append(f"The {r.choice(self.words['nouns'])} is [TBD].")
        for text in ("a well-known two-part answer", "Due 2026-03-14, call 555-010-7788",
                     "It is 5' 5\" wide", "The change was -5 at first"):  # fmt: skip
            if r.random() < 0.2:
                extra.append(text)
        if long_sheet:  # the rows beyond the limit stay beyond it
            lines = lines[: MAX_ROWS - len(extra)] + ["The last ones."] * (len(extra) + 20)
        for text in extra:
            at = r.randrange(1, min(len(lines), MAX_ROWS - len(extra)))
            lines.insert(at, text)
            if long_sheet:
                lines.pop()
        if long_sheet:
            for what, text in (("hidden", "It\u00a0is late."), ("placeholder", "It is [TBD].")):
                if what not in planted | purpose and r.random() < spec.mistakes:
                    lines[-1], planted[what] = text, "beyond the row limit"
                    break
        paragraphs = [Paragraph(text, font, size) for text in lines]
        seen = min(len(lines), MAX_ROWS)
        for what, value in slip.items():
            setattr(paragraphs[r.randrange(seen)], what, value)
        if r.random() < 0.4:
            shows.add("color")
            paragraphs[r.randrange(seen)].color = r.choice(CUSTOM if departs("color") else PICKER)
        if kind != SHEET and r.random() < 0.6:
            shows.add("bullets")
            for level in (1, 1, 2, 2, 3)[: r.randint(2, 5)]:
                bullet = (level, str(look["bullets"])[level - 1])
                paragraphs.append(Paragraph(self._sentence(), font, size, bullet=bullet))
        f = MixedFile(
            f"{self.slug}-file-{n:04}", name, folder, fmt, paragraphs,
            look.get("height" if kind == SHEET else "spacing", 1.0),  # type: ignore[arg-type]
            numbers=r.random() < 0.5, error=bool(departs("error")),
            unread=r.random() < spec.unread, shows=shows & set(PROPERTIES[kind]),
            planted=planted, exceptions=purpose, exempt=in_archive,
        )  # fmt: skip
        self._apply_rules(f)
        if in_archive:
            f.exceptions |= dict.fromkeys(f.planted, "exempted by the owner")
            f.planted = {}
        return f

    def _apply_rules(self, f: MixedFile) -> None:
        """Under a rule the key follows what was written, whoever meant what by it."""
        rows = f.paragraphs[:MAX_ROWS]
        text = "\n".join(p.text for p in rows if '5"' not in p.text)
        for what in self.spec.rules:
            if what not in f.shows or f.exempt:
                continue
            beyond = f.planted.get(what) == "beyond the row limit"
            if what == "font":
                broken = any(p.font != self.right["font"] for p in f.paragraphs[:MAX_ROWS])
            elif what in ("dash", "quotes"):
                marks = DASHES if what == "dash" else QUOTES
                others = [v for k, v in marks.items() if k != self.right[what]]
                broken = any(v in text if what == "dash" else any(c in text for c in v)
                             for v in others)  # fmt: skip
            else:
                broken = any(
                    c in text for c in ("\u00a0\u200b" if what == "hidden" else ("[TBD]",))
                )
            f.planted.pop(what, None)
            f.exceptions.pop(what, None)
            f.ruled.add(what)
            if broken or beyond:
                f.planted[what] = "beyond the row limit" if beyond else "against a rule"
