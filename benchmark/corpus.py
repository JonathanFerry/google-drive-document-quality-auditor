"""Made-up Drives with a known answer. This file must not import drivenorm.

The answer key is what this generator planted, under the policy below. It is never
worked out from the files, and it knows none of the tool's thresholds.

Policy
  1. The owner of a Drive has one house style per property: a font, a kind of dash, ...
  2. A file that departs from it by mistake is a deviation, however many files make the
     same mistake and however small the Drive is.
  3. A file that departs from it on purpose is not a deviation: straight quotes in code,
     a letter in its own font, a template with an open [TBD], a folder with its own font.
  4. A rule of the owner outranks what most files do. If the rule says curly quotes and
     90% of the files have straight ones, those 90% are deviations.
  5. A file the owner exempted has no deviations.

Points 2 and 3 cannot be told from the files alone. The tool is expected to miss some of
the first and to flag some of the second; leaving them out would flatter it.
"""

# ruff: noqa: SIM905  (a list of words is easier to read without quotes)
from __future__ import annotations

import random
from dataclasses import dataclass, field

DOC, SHEET, SLIDE = "doc", "sheet", "slide"
FORMATS = {
    "Google Doc": DOC, "Google Sheet": SHEET, "Google Slides": SLIDE,
    "Word": DOC, "Excel": SHEET, "PowerPoint": SLIDE,
}  # fmt: skip
EXTENSION = {"Word": ".docx", "Excel": ".xlsx", "PowerPoint": ".pptx"}
# What is judged in which kind of file. Text size and spacing in slides are left out
# because the tool says that it does not check them.
COMMON = ("dash", "quotes", "font", "color", "hidden", "placeholder", "name", "location")
PROPERTIES = {
    DOC: (*COMMON, "size", "spacing", "bullets"),
    SHEET: (*COMMON, "size", "spacing", "error"),
    SLIDE: (*COMMON, "bullets"),
}
MAX_ROWS = 60  # the row limit every run uses, so that some sheets are read in part

DASHES = {"hyphen": " - ", "em dash": "\u2014", "en dash": " \u2013 "}
QUOTES = {"curly": "\u201c\u201d", "straight": '""'}
SPACINGS = (1.0, 1.15, 1.5, 2.0)
HEIGHTS = (20, 24, 28, 32)  # pixels
NUMBERINGS = ("#{}", "({})", "- {}")
PICKER = ("#ff0000", "#0000ff", "#38761d", "#990000")  # in Google's color picker
CUSTOM = ("#c0504d", "#1f497d", "#00b050", "#7030a0")  # Office colors that are not

WORDS = {
    "development": {
        "nouns": "bridge river tent map rope lantern ridge valley ranger cabin trail".split(),
        "verbs": "opens closes floods needs repair waits holds shines leads north turns".split(),
        "topics": "Trip Survey Camp Hike Storm Repair".split(),
        "categories": ("Packing List", "Permit"),
        "fonts": ("Georgia", "Lora", "Arial", "Verdana", "Roboto"),
        "sizes": (10, 11, 12, 14),
        "bullets": ("●○■", "•◦▪", "➢✓❖"),
    },
    "holdout": {
        "nouns": "sample buffer plate assay freezer réactif culture enzyme étude gel".split(),
        "verbs": "thaws expires remains arrives stays cold is counted passes fails settles".split(),
        "topics": "Batch Assay Stock Culture Essai Transfer".split(),
        "categories": ("Protocol", "Inventory", "Order"),
        "fonts": ("Merriweather", "Calibri", "Open Sans", "Times New Roman", "Courier New"),
        "sizes": (9, 10.5, 11, 13),
        "bullets": ("▪▫●", "–•○", "◆◇■"),
    },
}  # fmt: skip


@dataclass(frozen=True)
class DriveSpec:
    """One made-up Drive. ``mistakes`` is the share of files that get a property wrong."""

    name: str
    files: int
    mistakes: float
    systematic: bool = False  # everyone makes the same mistake, not each their own
    rule: str = ""  # "agrees" or "conflicts": a rule for quotes, against what most files do
    own_font_folder: float = 0.0  # share of files in a folder that has its own font
    archive: bool = False  # a folder that the owner exempted
    unread: float = 0.0  # share of files that Google does not give


@dataclass
class Paragraph:
    text: str
    font: str
    size: float
    color: str = ""
    bullet: tuple[int, str] | None = None  # (level from 1, glyph)


@dataclass
class File:
    id: str
    name: str
    folder: str
    format: str
    paragraphs: list[Paragraph]  # in a sheet, one per row
    spacing: float  # line spacing, or the row height in pixels
    numbers: bool = False
    error: bool = False
    unread: bool = False
    shows: set[str] = field(default_factory=set)  # the properties that can be judged in it
    planted: dict[str, str] = field(default_factory=dict)  # property -> how the mistake looks
    exceptions: dict[str, str] = field(default_factory=dict)  # property -> why it is on purpose
    exempt: bool = False

    @property
    def kind(self) -> str:
        return FORMATS[self.format]


@dataclass
class Drive:
    spec: DriveSpec
    rules: str  # the owner's rules file
    files: list[File]


DEVELOPMENT = [
    DriveSpec("tiny", 8, 0.05),
    DriveSpec("small", 14, 0.05),
    DriveSpec("small, many mistakes", 14, 0.12),
    DriveSpec("medium, tidy", 40, 0.0),
    DriveSpec("medium", 40, 0.04),
    DriveSpec("medium, one habitual mistake", 40, 0.08, systematic=True),
    DriveSpec("medium, a common habitual mistake", 40, 0.15, systematic=True),
    DriveSpec("medium, rule agrees", 40, 0.05, rule="agrees"),
    DriveSpec("medium, rule conflicts", 40, 0.05, rule="conflicts"),
    DriveSpec("medium, small folder with its own font", 40, 0.04, own_font_folder=0.08),
    DriveSpec("medium, large folder with its own font", 40, 0.04, own_font_folder=0.3),
    DriveSpec("medium, archive", 40, 0.05, archive=True),
    DriveSpec("medium, unread files", 40, 0.05, unread=0.08),
    DriveSpec("large", 110, 0.03),
    DriveSpec("large, messy", 110, 0.1),
]
HOLDOUT = [
    DriveSpec("tiny", 6, 0.08),
    DriveSpec("at the border", 11, 0.06),
    DriveSpec("small", 19, 0.07),
    DriveSpec("small, systematic", 19, 0.1, systematic=True),
    DriveSpec("small, rule conflicts", 19, 0.06, rule="conflicts"),
    DriveSpec("medium, tidy", 33, 0.0),
    DriveSpec("medium", 33, 0.03),
    DriveSpec("medium, messy", 33, 0.14),
    DriveSpec("medium, systematic and unread", 52, 0.09, systematic=True, unread=0.1),
    DriveSpec("medium, rule agrees and archive", 52, 0.06, rule="agrees", archive=True),
    DriveSpec("medium, rule conflicts and own font", 52, 0.04, rule="conflicts",
              own_font_folder=0.09),
    DriveSpec("medium, common systematic mistake", 52, 0.18, systematic=True),
    DriveSpec("medium, own font and archive", 52, 0.05, own_font_folder=0.25, archive=True),
    DriveSpec("large", 95, 0.02),
    DriveSpec("large, unread files", 95, 0.05, unread=0.04),
    DriveSpec("large, systematic", 150, 0.06, systematic=True),
]  # fmt: skip
SETS = {"development": DEVELOPMENT, "holdout": HOLDOUT}


def build(which: str) -> list[Drive]:
    return [_Builder(which, spec).drive() for spec in SETS[which]]


class _Builder:
    def __init__(self, which: str, spec: DriveSpec) -> None:
        self.random = r = random.Random(f"{which}/{spec.name}/2026")
        self.spec, self.words = spec, WORDS[which]
        self.slug = f"{which[:3]}-{SETS[which].index(spec):02}"
        self.house = {
            "font": r.choice(self.words["fonts"]),
            "size": r.choice(self.words["sizes"]),
            "dash": r.choice(list(DASHES)),
            "quotes": r.choice(list(QUOTES)),
            "bullets": r.choice(self.words["bullets"]),
            "numbering": r.choice(NUMBERINGS),
            "spacing": r.choice(SPACINGS),
            "height": r.choice(HEIGHTS),
        }
        # A habitual mistake is the same wrong choice each time.
        self.habit = {p: self._other(p) for p in self.house}

    def _other(self, what: str) -> object:
        choices = {
            "font": self.words["fonts"], "size": self.words["sizes"], "dash": list(DASHES),
            "quotes": list(QUOTES), "bullets": self.words["bullets"], "numbering": NUMBERINGS,
            "spacing": SPACINGS, "height": HEIGHTS,
        }[what]  # fmt: skip
        return self.random.choice([c for c in choices if c != self.house[what]])

    def _wrong(self, what: str) -> object:
        return self.habit[what] if self.spec.systematic else self._other(what)

    def drive(self) -> Drive:
        files = [self._file(n) for n in range(self.spec.files)]
        rules = ""
        if self.spec.rule:
            right = self.house["quotes"]
            if self.spec.rule == "conflicts":  # the owner wants what most files do not have
                right = next(q for q in QUOTES if q != right)
            rules += f'[[rule]]\nfeature = "quotes"\nallowed = ["{right}"]\n'
            for f in files:
                self._apply_quotes_rule(f, right)
        if self.spec.archive:
            rules += '[[exempt]]\npath = "Archive/*"\n'
        return Drive(self.spec, rules, files)

    @staticmethod
    def _apply_quotes_rule(f: File, right: str) -> None:
        """Under a rule, the key follows the characters that were written."""
        text = "".join(p.text for p in f.paragraphs[:MAX_ROWS] if '5"' not in p.text)
        wrong = any(c in text for q, chars in QUOTES.items() if q != right for c in chars)
        f.planted.pop("quotes", None)
        f.exceptions.pop("quotes", None)
        if wrong and not f.exempt:
            f.planted["quotes"] = "against a rule"

    def _sentence(self) -> str:
        r, w = self.random, self.words
        return f"the {r.choice(w['nouns'])} {r.choice(w['verbs'])}"

    def _file(self, n: int) -> File:
        r, spec, house = self.random, self.spec, self.house
        fmt = r.choices(list(FORMATS), weights=(45, 25, 14, 8, 5, 3))[0]
        kind = FORMATS[fmt]
        planted: dict[str, str] = {}
        exceptions: dict[str, str] = {}

        def mistake(what: str) -> bool:
            if what not in PROPERTIES[kind] or r.random() >= spec.mistakes:
                return False
            planted[what] = "all through the file"
            return True

        # Name and place
        numbering = house["numbering"]
        if mistake("name"):
            numbering, planted["name"] = self._wrong("numbering"), "another numbering"
        topic = r.choice(self.words["topics"])
        folder, title = topic, topic
        in_archive = spec.archive and r.random() < 0.15
        if r.random() < 0.35:
            category = self.words["categories"][n % len(self.words["categories"])]
            folder, title = f"{category}s", f"{category}: {topic}"
        if in_archive:
            folder = "Archive"
        elif ":" in title and mistake("location"):
            folder, planted["location"] = topic, "in another folder"
        name = f"{title} {str(numbering).format(n + 1)}" + EXTENSION.get(fmt, "")

        # Look
        font, size = house["font"], house["size"]
        slip = {}  # what is wrong in one paragraph only
        for what in ("font", "size"):
            if mistake(what):
                if r.random() < 0.5:
                    slip[what], planted[what] = self._wrong(what), "in one paragraph"
                elif what == "font":
                    font = self._wrong(what)
                else:
                    size = self._wrong(what)
        spacing = house["height"] if kind == SHEET else house["spacing"]
        if mistake("spacing"):
            spacing = self._wrong("height" if kind == SHEET else "spacing")
        if r.random() < 0.02:
            font, slip = r.choice(("Comic Sans MS", "Oswald")), {}
            planted.pop("font", None)
            exceptions["font"] = "a letter in its own font"
        elif r.random() < spec.own_font_folder and not in_archive and ":" not in title:
            folder, font = "Newsletter", "Playfair Display"
            slip.pop("font", None)
            planted.pop("font", None)
            exceptions["font"] = "a folder with its own font"

        # Text
        long_sheet = kind == SHEET and r.random() < 0.15
        count = MAX_ROWS + 20 if long_sheet else r.randint(5, 9)
        lines = [self._sentence().capitalize() + "." for _ in range(count)]
        shows = {"font", "size", "spacing", "hidden", "placeholder", "name", "error"}
        if ":" in title:
            shows.add("location")

        def place(text: str) -> int:
            """Put a line at a random place among the rows that are read."""
            at = r.randrange(1, min(len(lines), MAX_ROWS))
            lines.insert(at, text)
            return at

        dash = house["dash"]
        if r.random() < 0.8:
            shows.add("dash")
            wrong = mistake("dash")
            other = self._wrong("dash") if wrong else dash
            whole = r.random() < 0.5
            for k in range(3):
                used = other if k == 0 or (wrong and whole) else dash
                place(f"{self._sentence()}{DASHES[used]}{self._sentence()}.")
            if wrong and not whole:
                planted["dash"] = "one among several right ones"
        if r.random() < 0.8:
            shows.add("quotes")
            style = self._wrong("quotes") if mistake("quotes") else house["quotes"]
            left, right = QUOTES[style]
            for _ in range(2):
                place(f"They said {left}{self._sentence()}{right} today.")
            if house["quotes"] == "curly" and "quotes" not in planted and r.random() < 0.05:
                place('print("done")')
                exceptions["quotes"] = "straight quotes in code"
        if mistake("hidden"):
            at = r.randrange(min(len(lines), MAX_ROWS))
            lines[at] = lines[at].replace(" ", r.choice("\u00a0\u200b"), 1)
        if mistake("placeholder"):
            place(f"The {r.choice(self.words['nouns'])} is [TBD].")
        elif r.random() < 0.02:
            place("Name of the site: [TBD]")
            exceptions["placeholder"] = "a template that is meant to have it"
        # Text that looks like a deviation to a careless check
        for text in ("a well-known two-part answer", "Due 2026-03-14, call 555-010-7788",
                     "It is 5' 5\" wide", "The change was -5 at first"):  # fmt: skip
            if r.random() < 0.25:
                place(text)
        if long_sheet:  # a mistake in the rows beyond the limit
            unseen = [p for p in ("hidden", "placeholder") if p not in planted | exceptions]
            what = r.choice(unseen) if unseen else ""
            if what and r.random() < max(spec.mistakes * 4, 0.1):
                lines[-1] = "It is [TBD]." if what == "placeholder" else "It\u00a0is late."
                planted[what] = "beyond the row limit"

        paragraphs = [Paragraph(text, font, size) for text in lines]
        for what, value in slip.items():
            setattr(paragraphs[r.randrange(min(len(lines), MAX_ROWS))], what, value)
        if r.random() < 0.4:
            shows.add("color")
            wrong = mistake("color")
            chosen = r.choice(CUSTOM if wrong else PICKER)
            paragraphs[r.randrange(min(len(lines), MAX_ROWS))].color = chosen
        if kind != SHEET and r.random() < 0.6:
            shows.add("bullets")
            glyphs = self._wrong("bullets") if mistake("bullets") else house["bullets"]
            for level in (1, 1, 2, 2, 3)[: r.randint(2, 5)]:
                bullet = (level, str(glyphs)[level - 1])
                paragraphs.append(Paragraph(self._sentence(), font, size, bullet=bullet))
        f = File(
            f"{self.slug}-file-{n:04}", name, folder, fmt, paragraphs, spacing,
            numbers=r.random() < 0.5, error=mistake("error"),
            unread=r.random() < spec.unread, shows=shows & set(PROPERTIES[kind]),
            planted=planted, exceptions=exceptions, exempt=in_archive,
        )  # fmt: skip
        if in_archive:
            f.exceptions |= dict.fromkeys(planted, "exempted by the owner")
            f.planted = {}
        return f
