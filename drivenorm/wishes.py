"""Turn a person's own list, in plain words, into rules.

    Replace em dash with -
    Remove smart quotes from Sheets
    Use Georgia in Docs
    Files named "Invoice: *" belong in "Records/Invoices"

This is pattern matching on this computer, not an AI model: nothing is sent
anywhere. A line is used only if it starts with a word that says what to do and holds
no word that limits it. Every other line is reported, never guessed at.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from drivenorm.features import CONDITIONAL_DEFAULTS
from drivenorm.rules import KINDS, PALETTE_WORD, Place, Rule, Rules

TEXT_KINDS = ("doc", "slide")
FONT_ALIASES = {"tnr": "Times New Roman"}
FONTS = """Arial|Arimo|Calibri|Cambria|Cardo|Century Gothic|Comic Sans MS|Courier New|EB Garamond|
Georgia|Helvetica|Inter|Lato|Lora|Merriweather|Montserrat|Nunito|Open Sans|Oswald|
Playfair Display|Poppins|PT Serif|Raleway|Roboto|Roboto Mono|Source Sans Pro|Spectral|
Times New Roman|Tahoma|Trebuchet MS|Ubuntu|Verdana""".replace("\n", "").split("|")
FONT = re.compile("|".join(rf"\b{re.escape(f)}\b" for f in [*FONTS, *FONT_ALIASES]), re.I)
STANDARD_BULLETS = tuple(f"level {n + 1}: {'●○■'[n % 3]}" for n in range(9))
HEX = re.compile(r"#[0-9a-f]{6}\b")
DASHES = {
    "em dash": r"em[- ]dash|—",
    "en dash": r"en[- ]dash|–",
    "minus sign": r"minus sign|−",
}


# "Never use X" and "avoid X" mean "remove X". "Use Y, not X" means "replace X with Y".
AVOID = re.compile(r"(?:(?:never|do not|don't) use|avoid|no|stop using)(?: using)? (.+)")
INSTEAD = re.compile(r"(?:use|prefer) (.+?),? (?:(?:and )?not|instead of|rather than) (.+)")
# A line with one of these says when to leave something alone, which no rule here can.
LIMITS = re.compile(
    r"\b(never|not|don't|except|unless|but|if|when|outside|out of|apart from|aside from|other than|"
    r"besides|ignore|skip|fine|ok|okay|allowed|acceptable|optional|where)\b"
)
# What a line can open with. These name what is right ...
WANTED = ("use", "prefer", "keep")
# ... and these name what is wrong, or what has to be the same everywhere.
UNWANTED = frozenset({
    "address", "change", "clean", "clear", "convert", "correct", "delete", "demote", "ensure",
    "find", "fix", "make", "normalise", "normalize", "organise", "organize", "remove", "rename",
    "repair", "replace", "resolve", "set", "standardise", "standardize", "standardized", "swap",
    "switch", "trim", "turn", "unresolved",
})  # fmt: skip


SPLIT = re.compile(r"\b(?:with|to|into)\b")


@dataclass
class Line:
    """One line of the list, tidied for matching."""

    raw: str
    text: str
    kinds: tuple[str, ...]
    limited: bool = False

    @property
    def about_names(self) -> bool:
        return bool(re.search(r"\b(file ?names?|titles?|named)\b", self.text))

    @property
    def target(self) -> str:
        """What comes after 'with' or 'to'."""
        parts = SPLIT.split(self.text, maxsplit=1)
        return parts[1].strip() if len(parts) == 2 else ""

    @property
    def source(self) -> str:
        return SPLIT.split(self.text, maxsplit=1)[0]


@dataclass
class Understood:
    rules: Rules = field(default_factory=Rules)
    lines: list[tuple[str, str]] = field(default_factory=list)  # (their line, what it became)
    covered: list[tuple[str, str]] = field(default_factory=list)  # no rule needed, and why
    unknown: list[str] = field(default_factory=list)


def tidy(raw: str) -> Line:
    text = re.sub(r"^\s*(?:[-*•●○]\s+|\d+[.)]\s+)?(?:\[[ xX]?\]\s*)?", "", raw).strip()
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'").lower()
    text = re.sub(r"\bw/\s*", "with ", text)
    # Google leaves a heading out of the outline when it is too long to be one.
    text = re.sub(r"\bheadings not in (the )?outline\b", "long headings", text)
    sheet = re.search(r"\b(g?sheets?|spreadsheets?|excel|cells?)\b", text)
    doc = re.search(r"\b(g?docs?|documents?|word)\b(?! titles?| names?)", text)
    slides = re.search(r"\b(g?slides?|presentations?|powerpoint|decks?)\b", text)
    text = re.sub(r"^always (?!be\b)", "", text)
    avoid, instead = AVOID.fullmatch(text), INSTEAD.fullmatch(text)
    if avoid:
        text = f"remove {avoid[1]}"
    elif instead:
        text = f"replace {instead[2]} with {instead[1]}"
    limited = bool(LIMITS.search(text))
    text = text.replace("!=", "not")
    kinds = tuple(k for k, hit in (("doc", doc), ("sheet", sheet), ("slide", slides)) if hit)
    return Line(raw.strip(), text, kinds or KINDS, limited)


def font_name(text: str) -> str:
    text = text.lower()
    return FONT_ALIASES.get(text) or next(f for f in FONTS if f.lower() == text)


def _fonts(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(font_name(m[0]) for m in FONT.finditer(text)))


def _font(line: Line) -> list[Rule] | None:
    if not re.search(r"\bfonts?\b", line.text) and not FONT.search(line.text):
        return None
    wanted = _fonts(line.target)
    if not wanted and re.search(r"\b(use|only|everything in)\b", line.text):
        wanted = _fonts(line.text)
    if not wanted:
        unwanted = _fonts(line.text) if re.match(r"(change|remove|replace)\b", line.text) else ()
        if not unwanted:
            return None
        return [Rule("font", line.kinds, "review", "Use your usual font", forbidden=unwanted)]
    said = " or ".join(wanted)
    advice = f"Use {said}, unless the file should keep its own font"
    rules = [Rule("font", line.kinds, "review", advice, wanted)]
    if "sheet" in line.kinds:
        rules.append(Rule("font of empty cells", ("sheet",), "fix", f"Use {said}", wanted))
    return rules


def _dash(line: Line) -> list[Rule] | None:
    feature = "dash in name" if line.about_names else "dash"
    if line.about_names and re.search(r"not \"?-\"?", line.text):
        return [Rule(feature, KINDS, "fix", "Use -", ("hyphen",))]
    found = tuple(name for name, p in DASHES.items() if re.search(p, line.source))
    if not found:
        return None
    advice = f"Use {line.target}" if line.target else "Replace it"
    return [Rule(feature, line.kinds, "fix", advice, forbidden=found)]


def _quotes(line: Line) -> list[Rule] | None:
    if "quote" not in line.source:
        return None
    curly = bool(re.search(r"\b(smart|curly)\b", line.source))
    straight = bool(re.search(r"\b(regular|straight|plain)\b", line.source))
    if curly == straight:
        return None
    if line.text.startswith(WANTED):
        curly = not curly
    bad, good = ("curly", "straight") if curly else ("straight", "curly")
    return [Rule("quotes", line.kinds, "fix", f"Use {good} quotes", forbidden=(bad,))]


def _arrows(line: Line) -> list[Rule] | None:
    found = tuple(f"typed {a}" for a in ("->", "=>") if a in line.source)
    advice = "Use an arrow symbol, unless it is code"
    return [Rule("arrow", line.kinds, "fix", advice, forbidden=found)] if found else None


def _tags(line: Line) -> list[Rule] | None:
    found = tuple(
        f"[{t.upper()}]" for t in ("tbd", "tbi", "tbu") if re.search(rf"\b{t}\b", line.text)
    )
    advice = "Fill in the missing text, or delete the tag"
    return [Rule("placeholder", line.kinds, "review", advice, forbidden=found)] if found else None


def _numbering(line: Line) -> list[Rule] | None:
    if not line.about_names or "#" not in line.source or not line.target:
        return None
    if re.search(r"\(#\)", line.source):
        bad = "(1)"
    elif re.search(r"- ?#", line.source):
        bad = "- 1"
    else:
        bad = "1"
    good = "- 1" if re.search(r"- ?#", line.target) else "#1"
    return [Rule("name numbering", KINDS, "fix", f"Write the number as {good}", forbidden=(bad,))]


def _separator(line: Line) -> list[Rule] | None:
    if not line.about_names or not re.search(r"\" - \"|' - '", line.source):
        return None
    advice = "Split category and title with a colon"
    return [Rule("name separator", KINDS, "fix", advice, forbidden=("dash with spaces",))]


def _color_places(line: Line) -> list[tuple[str, tuple[str, ...]]]:
    """Where a color can be, in the kinds of file the line is about."""
    places = (("text color", KINDS), ("highlight color", TEXT_KINDS), ("cell color", ("sheet",)))
    found = [(f, tuple(k for k in kinds if k in line.kinds)) for f, kinds in places]
    return [(f, kinds) for f, kinds in found if kinds]


def _hex_swap(line: Line) -> list[Rule] | None:
    old, new = HEX.search(line.source), HEX.search(line.target)
    if not old or not new:
        return None
    return [
        Rule(feature, kinds, "fix", f"Use {new[0]}", forbidden=(old[0],))
        for feature, kinds in _color_places(line)
    ]  # fmt: skip


def _link(line: Line) -> list[Rule] | None:
    color = HEX.search(line.text)
    if not re.search(r"\b(hyper)?links?\b", line.text) or not color:
        return None
    return [Rule("link color", line.kinds, "fix", f"Use {color[0]}", (color[0],))]


def _conditional(line: Line) -> list[Rule] | None:
    if "conditional" not in line.text:
        return None
    allowed = (PALETTE_WORD, *sorted(CONDITIONAL_DEFAULTS))
    advice = "Keep the formatting rule and use one of Google's colors"
    return [Rule("conditional formatting color", ("sheet",), "review", advice, allowed)]


def _palette(line: Line) -> list[Rule] | None:
    highlight = "highlight" in line.text
    if not highlight and not ("color" in line.text and "custom" in line.text):
        return None
    advice = "Use the nearest color in Google's picker"
    return [
        Rule(f, kinds, "fix", advice, (PALETTE_WORD,))
        for f, kinds in _color_places(line)
        if not highlight or f == "highlight color"
    ]


def _tab(line: Line) -> list[Rule] | None:
    match = re.search(r"\btabs?\b.*\bto \"([^\"]+)\"", line.text)
    if not match:
        return None
    name = line.raw[line.raw.lower().rfind(match[1]) :][: len(match[1])]
    return [
        Rule("tab name", ("doc",), "fix", f"Rename the tab to {name}", (name, "one of several"))
    ]


def _never(feature: str, pattern: str, level: str, advice: str,
           kinds: tuple[str, ...] = KINDS) -> Callable[[Line], list[Rule] | None]:  # fmt: skip
    """A line that means: this should not be there at all."""

    def match(line: Line) -> list[Rule] | None:
        wanted = tuple(k for k in kinds if k in line.kinds)
        if not wanted or not re.search(pattern, line.text):
            return None
        return [Rule(feature, wanted, level, advice, ())]

    return match


def _bullets(line: Line) -> list[Rule] | None:
    if "bullet" not in line.text or "color" in line.text:
        return None
    kinds = tuple(k for k in TEXT_KINDS if k in line.kinds)
    if not kinds:
        return None
    advice = "Use the normal bullet for that level (● ○ ■)"
    return [Rule("bullet", kinds, "fix", advice, STANDARD_BULLETS)]


# The first one that recognizes a line wins, so the narrow ones come first.
MATCHERS: tuple[Callable[[Line], list[Rule] | None], ...] = (
    _hex_swap,
    _link,
    _conditional,
    _palette,
    _numbering,
    _separator,
    _dash,
    _quotes,
    _arrows,
    _tags,
    _tab,
    _never("hidden character", r"\b(hidden|invisible|zero-width|non-?breaking)\b.*\b(char|space)",
           "fix", "Replace it with a normal space, or delete it"),
    _never("box symbol", r"[□❏]", "review", "Delete it, or use a normal bullet or checkbox"),
    _never("error cell", r"\berrors?\b", "review", "Repair the formula, or clear the cell",
           ("sheet",)),
    _never("name extension", r"\bextensions?\b", "fix", "Remove the extension from the name"),
    _never("name marker", r"follow-?up indicator|\* .*(names?|titles?)|asterisk", "fix",
           "Remove the * from the name"),
    _never("long heading", r"\b(demote|long)\b.*\bheadings?\b", "review",
           "Make it normal text if it is not a heading", ("doc",)),
    _never("yes/no text", r"\bcheckbox", "review", "Turn the column into checkboxes", ("sheet",)),
    _never("import note", r"\b(comment filler|import(ed)? (note|comment)s?)\b", "fix",
           "Delete the note", ("sheet",)),
    _never("unused grid", r"\b(remove|delete|trim|unused|empty)\b.*\b(rows?|columns?)\b", "fix",
           "Delete the empty rows and columns", ("sheet",)),
    _font,
    _bullets,
)  # fmt: skip
PLACE = re.compile(r"files? named [\"“]([^\"”]+)[\"”].*\bin(?:to)? [\"“]([^\"”]+)[\"”]", re.I)
CONSISTENT = re.compile(r"\b(standardi[sz]e|normali[sz]e|consistent|same)\b")
DUPLICATE = re.compile(r"\bduplicates?\b.*\bnames?\b|\bnames?\b.*\bduplicates?\b")


def describe(rule: Rule) -> str:
    kinds = " and ".join(f"{k.capitalize()}s" for k in rule.kinds)
    where = "" if rule.kinds == KINDS else f" in {kinds}"
    if rule.allowed is None:
        return f"{rule.feature}{where}: never {' or '.join(rule.forbidden)}"
    if not rule.allowed:
        return f"{rule.feature}{where}: none"
    shown = "the normal ● ○ ■" if rule.allowed == STANDARD_BULLETS else " or ".join(rule.allowed)
    return f"{rule.feature}{where}: only {shown}"


def matchers(line: Line) -> tuple[Callable[[Line], list[Rule] | None], ...]:
    """Most lines name what is wrong. One that starts with "use" or "keep" names what is
    right, so what would forbid the thing it names must not see it."""
    first = re.split(r"[\s:,]", line.text, maxsplit=1)[0]
    if line.limited or first not in (*WANTED, *UNWANTED):
        return ()
    if first in WANTED:
        return (_quotes,) if first == "keep" else (_link, _quotes, _font, _bullets)
    return MATCHERS


def understand(text: str) -> Understood:
    result = Understood()
    for raw in text.splitlines():
        line = tidy(raw)
        if not line.text or line.text.startswith("#"):
            continue
        place = PLACE.search(line.raw)
        if place:
            result.rules.places.append(Place(place[1], place[2].strip("/")))
            result.lines.append((line.raw, f"location: {place[1]} in {place[2]}"))
            continue
        # Sizes and spacing in slides are not checked, so do not say that they are.
        unread = line.kinds == ("slide",) and re.search(r"\b(size|spacing)\b", line.text)
        rules = next((r for m in matchers(line) if (r := m(line))), None)
        if rules:
            result.rules.rules += [r for r in rules if r not in result.rules.rules]
            result.lines.append((line.raw, "; ".join(describe(r) for r in rules)))
        elif DUPLICATE.search(line.text):
            result.covered.append((line.raw, "always checked"))
        elif CONSISTENT.search(line.text) and not unread:
            result.covered.append((line.raw, "no exact value given, so your baseline decides"))
        else:
            result.unknown.append(line.raw)
    return result
