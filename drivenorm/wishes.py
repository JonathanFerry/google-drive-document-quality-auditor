"""Turn a person's own list, in plain words, into rules.

    Replace em dash with -
    Remove smart quotes from Sheets
    Use Georgia in Docs
    Files named "Invoice: *" belong in "Records/Invoices"

This is pattern matching on this computer, not an AI model: nothing is sent
anywhere. A line is used only if it starts with a word that says what to do, gives one
instruction, and has no word that is not in the list below. Limits can be phrased in
endless ways ("except", "save", "leaving ... alone"), so they are not looked for: any
unknown word is enough. Every such line is reported, never guessed at.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from drivenorm.features import CONDITIONAL_DEFAULTS
from drivenorm.rules import KINDS, PALETTE_WORD, Place, Rule, Rules
from drivenorm.text import GLUED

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
# What a line can open with. These name what is right ...
WANTED = {"use", "prefer", "keep"}
# ... these name what is wrong, and the others want one value everywhere, or name it after "to".
_UNWANTED = """change clean clear convert delete demote fix remove rename replace swap switch
trim"""
_ALIKE = """address ensure find make normalise normalize organise organize resolve set standardise
standardize standardized turn unresolved"""
_OTHER = """
a all an and any every everything everywhere file files from g google in incl including into of
or our my symbol symbols the to with cell cells deck decks doc docs document documents drive
excel gdoc gdocs gdrive gsheet gsheets gslide gslides powerpoint presentation presentations
sheet sheets slide slides spreadsheet spreadsheets word arrow arrows curly dash dashes em en
hyphen hyphens mark marks minus plain quotation quote quotes regular sign smart straight typed
black blue color colors colour colours custom cyan gray green grey highlight highlights magenta
orange purple red white yellow blank bullet bullets default font fonts normal odd size sizes
spacing square standard text unusual box boxes breaking character characters hidden invisible
non space spaces width zero placeholder placeholders tag tags tbd tbi tbu conditional error
errors formatting height row rows column columns empty extra unused checkbox checkboxes comment
comments filler import imported note notes asterisk duplicate duplicates extension extensions
filename filenames follow heading headings indicator indicators long name names number numbers
outline outlines tab tabs title titles up hyperlink hyperlinks link links consistent same true
false
"""
UNWANTED, ALIKE = set(_UNWANTED.split()), set(_ALIKE.split())
KNOWN = WANTED | UNWANTED | ALIKE | set(_OTHER.split())
# What can follow "in". "In bullets" or "in headings" is a limit that no rule here can have.
_PLACES = """a all and any every everything everywhere file files g google my of or our the
doc docs document documents drive excel gdoc gdocs gdrive gsheet gsheets gslide gslides powerpoint
presentation presentations sheet sheets slide slides spreadsheet spreadsheets word cell cells
name names filename filenames title titles tab tabs"""
PLACES = set(_PLACES.split())
_FONT_LINE = "blank font fonts from in invisible to with"
FONT_LINE = PLACES | WANTED | UNWANTED | ALIKE | set(_FONT_LINE.split())

SPLIT = re.compile(r"\b(?:with|to|into)\b")


@dataclass
class Line:
    """One line of the list, tidied for matching."""

    raw: str
    text: str
    kinds: tuple[str, ...]
    clear: bool = True  # one instruction, in known words only

    @property
    def verb(self) -> str:
        return re.split(r"[\s:,]", self.text, maxsplit=1)[0]

    @property
    def about_names(self) -> bool:
        return self.says(r"(file)?names?|titles?")

    def says(self, words: str) -> bool:
        return bool(re.search(rf"\b({words})\b", self.text))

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
    text = re.sub(
        r"\bheadings (not in (the )?outline|(that are )?too long)\b", "long headings", text
    )
    text = re.sub(r"^use (#[0-9a-f]{6}) (?:for|in) (all )?links\b", r"use \1 links", text)
    sheet = re.search(r"\b(g?sheets?|spreadsheets?|excel|cells?)\b", text)
    doc = re.search(r"\b(g?docs?|documents?|word)\b(?! titles?| names?)", text)
    slides = re.search(r"\b(g?slides?|presentations?|powerpoint|decks?)\b", text)
    text = re.sub(r"^(please )?(always )?", "", text).rstrip(". ")
    text = re.sub(r"^only use\b", "use", text)
    text = re.sub(r"^(\w+) should (?:only |always )?use (.+)$", r"use \2 in \1", text)
    text = re.sub(r"^ensure no\b", "remove", text)
    text = re.sub(r"\b(em|en)(?: and | or | & |/)(em|en)[- ]dash", r"\1 dash and \2 dash", text)
    avoid, instead = AVOID.fullmatch(text), INSTEAD.fullmatch(text)
    if avoid:
        text = f"remove {avoid[1]}"
    elif instead:
        text = f"replace {instead[2]} with {instead[1]}"
        if FONT.search(instead[1]):  # "use Arial, not Georgia" wants Arial everywhere
            text = f"use {instead[1]} {FONT.sub('', instead[2]).strip(', ')}".strip()
    clear = _clear(text)
    text = text.replace("!=", "not")
    kinds = tuple(k for k, hit in (("doc", doc), ("sheet", sheet), ("slide", slides)) if hit)
    return Line(raw.strip(), text, kinds or KINDS, clear)


def _clear(text: str) -> bool:
    if re.search(r"\b(in|from|of|under) \"", text):
        return False  # a part of the Drive. Only a rules file can say that
    text = FONT.sub(" ", re.sub(r"\"[^\"]*\"|'[^']*'|#[0-9a-f]{6}", " ", text))
    words = re.findall(r"[^\W\d_]+", text)
    where = re.search(r"\b(?:in|from)\b(.*)", re.split(r"\bincl", SPLIT.split(text)[0])[0])
    return (
        set(words) <= KNOWN
        and (not where or set(re.findall(r"[^\W\d_]+", where[1])) <= PLACES)
        and not set(words[1:]) & (WANTED | UNWANTED | ALIKE)
        and len(SPLIT.findall(text)) <= 1
        and len(re.findall(r"\b(in|from)\b", text)) <= 1
        and not re.search(r"\bminus (?!sign)", text)
    )


def font_name(text: str) -> str:
    text = text.lower()
    return FONT_ALIASES.get(text) or next(f for f in FONTS if f.lower() == text)


def _fonts(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(font_name(m[0]) for m in FONT.finditer(text)))


def _font(line: Line) -> list[Rule] | None:
    if not set(re.findall(r"[^\W\d_]+", FONT.sub(" ", line.text))) - {"not"} <= FONT_LINE:
        return None  # it is about bullets, or numbers, or something else in the file
    named, wanted = _fonts(line.source), _fonts(line.target)
    if line.verb in WANTED or (not wanted and line.source.find("not ") >= 0):
        named, wanted = (), named
    elif wanted and not (named or re.search(r"fonts?\b|everything", line.source)):
        return None
    if line.verb in ALIKE and not wanted:
        return None
    if named and "not " not in line.source:
        advice = f"Use {' or '.join(wanted)}" if wanted else "Use your usual font"
        use = wanted[0] if len(wanted) == 1 else ""
        rules = [Rule("font", line.kinds, "review", advice, forbidden=named, use=use)]
        if wanted and "sheet" in line.kinds:
            rules.append(Rule("font of empty cells", ("sheet",), "fix", advice, forbidden=named,
                              use=use))  # fmt: skip
        return rules
    if not wanted:
        return None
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
    target = line.target.strip("\"'")
    good = [name for name, p in DASHES.items() if re.fullmatch(rf"(an? )?({p})", target)]
    use = "hyphen" if target in ("-", "hyphen", "a hyphen") else good[0] if good else ""
    return [Rule(feature, line.kinds, "fix", advice, forbidden=found, use=use)]


def _quotes(line: Line) -> list[Rule] | None:
    if "quote" not in line.source and "quotation" not in line.source:
        return None

    def named(text: str) -> tuple[bool, bool]:
        curly = re.search(r"\b(smart|curly)\b", text)
        return bool(curly), bool(re.search(r"\b(regular|straight|plain)\b", text))

    curly, straight = named(line.source)
    if curly == straight == False:  # noqa: E712  (neither: "convert quotes to straight")
        straight, curly = named(line.target)
    elif line.verb in ALIKE:
        return None  # "make curly quotes ..." can mean either
    elif line.verb in WANTED:
        curly, straight = straight, curly
    if curly == straight:
        return None
    bad, good = ("curly", "straight") if curly else ("straight", "curly")
    return [Rule("quotes", line.kinds, "fix", f"Use {good} quotes", forbidden=(bad,), use=good)]


def _arrows(line: Line) -> list[Rule] | None:
    advice = "Use an arrow symbol, unless it is code"
    found = []
    for typed, arrow in (("->", "→"), ("==>", "⇒"), ("=>", "")):
        if re.search(rf"(?<![-=]){typed}", line.source):
            target = line.target.strip("\"'")
            use = target if target in ("→", "⇒") else ""
            use = use or (arrow if target in ("arrows", "an arrow") else "")
            level = "fix" if use else "review"  # => can stand for either arrow
            found.append(
                Rule("arrow", line.kinds, level, advice, forbidden=(f"typed {typed}",), use=use)
            )
    return found or None


def _tags(line: Line) -> list[Rule] | None:
    found = tuple(
        f"[{t.upper()}]" for t in ("tbd", "tbi", "tbu") if re.search(rf"\b{t}\b", line.source)
    )
    if found and line.about_names:
        marks = tuple(m for f in found for m in (f, f"({f[1:-1]})"))
        return [Rule("name marker", KINDS, "fix", "Remove the tag from the name", forbidden=marks)]
    advice = "Fill in the missing text, or delete the tag"
    return [Rule("placeholder", line.kinds, "review", advice, forbidden=found)] if found else None


def _numbering(line: Line) -> list[Rule] | None:
    if not line.about_names or "#" not in line.source or not line.target:
        return None
    if re.search(r"\(#1?\)", line.source):
        bad: tuple[str, ...] = ("(1)",)
    elif re.search(r"- ?#", line.source):
        bad = ("- 1", "- #1")
    elif re.search(r"\w#", line.source):
        bad = (GLUED,)
    else:  # "#" for any number or for "#1": both are about a number with this sign
        bad = ("#1", GLUED)
    way = re.search(r"- #1|- ?#(?!\d)|- 1|\(#?1?\)|\w#1?|#1?", line.target)
    if not way or re.search(r"\d", line.target.replace("1", "", 1)):
        return None  # a way to number that is not known here
    good = (
        "- #1" if way[0] == "- #1" else "- 1" if way[0][0] == "-" else
        "(1)" if way[0][0] == "(" else "#1" if way[0][0] == "#" else GLUED
    )  # fmt: skip
    bad = tuple(b for b in bad if b != good)
    advice = f"Write the number as {good}"
    return [Rule("name numbering", KINDS, "fix", advice, forbidden=bad, use=good)]


def _separator(line: Line) -> list[Rule] | None:
    if not line.about_names or not re.search(r"\" - \"|' - '", line.source):
        return None
    advice = "Split category and title with a colon"
    bad = ("dash with spaces",)
    return [Rule("name separator", KINDS, "fix", advice, forbidden=bad, use="colon")]


def _color_places(line: Line) -> list[tuple[str, tuple[str, ...]]]:
    """Where a color can be, in the kinds of file the line is about."""
    places = (("text color", KINDS), ("highlight color", TEXT_KINDS), ("cell color", ("sheet",)))
    found = [(f, tuple(k for k in kinds if k in line.kinds)) for f, kinds in places]
    return [(f, kinds) for f, kinds in found if kinds]


def _hex_swap(line: Line) -> list[Rule] | None:
    old, new = HEX.findall(line.source), HEX.findall(line.target)
    if not old or len(new) != 1:
        return None
    return [
        Rule(feature, kinds, "fix", f"Use {new[0]}", forbidden=tuple(old), use=new[0])
        for feature, kinds in _color_places(line)
    ]  # fmt: skip


def _link(line: Line) -> list[Rule] | None:
    old, new = HEX.findall(line.source), HEX.findall(line.target)
    if line.verb not in UNWANTED:
        old, new = [], old + new
    if old:
        advice = f"Use {' or '.join(new)}" if new else "Use your usual link color"
        use = new[0] if len(new) == 1 else ""
        return [Rule("link color", line.kinds, "fix", advice, forbidden=tuple(old), use=use)]
    if new:
        return [Rule("link color", line.kinds, "fix", f"Use {' or '.join(new)}", tuple(new))]
    return None


def _conditional(line: Line) -> list[Rule] | None:
    if "conditional" not in line.text or line.target:
        return None
    if line.verb in UNWANTED and not line.says("not|custom"):
        return None  # it could mean: no conditional formatting at all
    allowed = (PALETTE_WORD, *sorted(CONDITIONAL_DEFAULTS))
    advice = "Keep the formatting rule and use one of Google's colors"
    return [Rule("conditional formatting color", ("sheet",), "review", advice, allowed)]


def _palette(line: Line) -> list[Rule] | None:
    highlight = "highlight" in line.text
    custom = line.says("custom") and (highlight or "color" in line.text)
    if (not custom and not (highlight and line.verb in ALIKE)) or HEX.search(line.text):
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
    advice = f"Rename the tab to {name}"
    old = re.search(r"\btabs? (?:named |called )?\"([^\"]+)\" to ", line.raw, re.I)
    if old:
        return [
            Rule(f, ("doc",), "fix", advice, forbidden=(old[1],), use=name)
            for f in ("tab name", "several tab names")
        ]
    return [
        Rule("tab name", ("doc",), "fix", advice, (name, "one of several")),
        Rule("several tab names", ("doc",), "fix", advice, (name,)),
    ]


def _never(feature: str, pattern: str, level: str, advice: str,
           kinds: tuple[str, ...] = KINDS) -> Callable[[Line], list[Rule] | None]:  # fmt: skip
    """A line that means: this should not be there at all."""

    def match(line: Line) -> list[Rule] | None:
        wanted = tuple(k for k in kinds if k in line.kinds)
        if not wanted or not re.search(pattern, line.source):
            return None
        return [Rule(feature, wanted, level, advice, ())]

    return match


def _bullets(line: Line) -> list[Rule] | None:
    said = {"wanted": "standard|normal|default", "unwanted": "square|custom|unusual|odd"}
    if "bullet" not in line.text or "color" in line.text or line.target:
        return None
    if line.verb not in ALIKE and not line.says(
        said["wanted" if line.verb in WANTED else "unwanted"]
    ):
        return None  # "use round bullets" is not what is checked
    kinds = tuple(k for k in TEXT_KINDS if k in line.kinds)
    if not kinds:
        return None
    advice = "Use the normal bullet for that level (● ○ ■)"
    return [Rule("bullet", kinds, "fix", advice, STANDARD_BULLETS)]


def _checkboxes(line: Line) -> list[Rule] | None:
    if "checkbox" not in line.target or "sheet" not in line.kinds:
        return None
    return [Rule("yes/no text", ("sheet",), "review", "Turn the column into checkboxes", ())]


_extension = _never(
    "name extension", r"\bextensions?\b", "fix", "Remove the extension from the name"
)
_marker = _never("name marker", r"follow-?up indicator|\* .*(names?|titles?)|asterisk", "fix",
                 "Remove the * from the name")  # fmt: skip
_heading = _never("long heading", r"\blong headings?\b", "review",
                  "Make it normal text if it is not a heading", ("doc",))  # fmt: skip
_grid = _never("unused grid", r"^(?!.*\bduplicate).*\b(rows?|columns?)\b", "fix",
               "Delete the empty rows and columns", ("sheet",))  # fmt: skip
Matcher = Callable[[Line], list[Rule] | None]
# A line about one of these is about nothing else, so "use Georgia in titles" is no rule
# for the text. The first topic that fits counts.
TOPICS: tuple[tuple[str, tuple[Matcher, ...]], ...] = (
    ("tabs?", (_tab,)),
    ("(file)?names?|titles?", (_tags, _numbering, _separator, _dash, _extension, _marker)),
    ("headings?", (_heading,)),
    ("(hyper)?links?", (_link,)),
    ("rows?|columns?", (_grid,)),
)
# The first one that recognizes a line wins, so the narrow ones come first.
MATCHERS: tuple[Matcher, ...] = (
    _hex_swap,
    _conditional,
    _palette,
    _dash,
    _quotes,
    _arrows,
    _tags,
    _never("hidden character", r"\b(hidden|invisible|zero-width|non-?breaking)\b.*\b(char|space)",
           "fix", "Replace it with a normal space, or delete it"),
    _never("box symbol", r"[□❏]", "review", "Delete it, or use a normal bullet or checkbox"),
    _checkboxes,
    _never("error cell", r"\berrors?\b", "review", "Repair the formula, or clear the cell",
           ("sheet",)),
    _extension,
    _marker,
    _never("import note", r"\b(comment filler|import(ed)? (note|comment)s?)\b", "fix",
           "Delete the note", ("sheet",)),
    _font,
    _bullets,
)  # fmt: skip
FOR_WANTED = {_link, _quotes, _font, _bullets}
FOR_ALIKE = {_link, _conditional, _palette, _quotes, _font, _bullets}
PLACE = re.compile(
    r'files? named "([^"]+)" (?:(?:should|must) )?(?:belongs?|go|be|live) in(?:to)? '
    r'(?:the folder )?"([^"]+)"(?: folder)?\.?',
    re.I,
)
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


def matchers(line: Line) -> tuple[Matcher, ...]:
    """Those that may see this line. What would forbid the thing a line names must not see
    a line that asks for it."""
    pool = next((ms for words, ms in TOPICS if line.says(words)), MATCHERS)
    if not line.clear:
        return ()
    if line.verb in UNWANTED:
        return pool
    if line.verb in ALIKE:
        return tuple(m for m in pool if m in FOR_ALIKE)
    if line.verb in WANTED and not line.target:  # not "prefer this to that"
        return tuple(m for m in pool if m in FOR_WANTED)
    return ()


def names_a_value(line: Line) -> bool:
    """Then "your baseline decides" would not be true."""
    dashes = any(re.search(p, line.text) for p in DASHES.values())
    look = FONT.search(line.text) or HEX.search(line.text) or line.target
    return bool(dashes or look or line.says("smart|curly|regular|straight|plain"))


def understand(text: str) -> Understood:
    result = Understood()
    for raw in text.splitlines():
        line = tidy(raw)
        if not line.text or line.text.startswith("#"):
            continue
        plain = re.sub(r"^\s*(?:[-*•●○]\s+|\d+[.)]\s+)?", "", line.raw)
        place = PLACE.fullmatch(re.sub("[“”]", '"', plain))
        if place:
            result.rules.places.append(Place(place[1], place[2].strip("/")))
            result.lines.append((line.raw, f"location: {place[1]} in {place[2]}"))
            continue
        # Sizes and spacing in slides are not checked, so do not say that they are.
        unread = line.kinds == ("slide",) and re.search(r"\b(size|spacing)\b", line.text)
        found = [r for m in matchers(line) if (r := m(line))]
        rules = found[0] if len(found) == 1 else None  # two topics in one line are unclear
        if rules:
            result.rules.rules += [r for r in rules if r not in result.rules.rules]
            result.lines.append((line.raw, "; ".join(describe(r) for r in rules)))
        elif not line.clear or line.verb not in KNOWN:
            result.unknown.append(line.raw)
        elif DUPLICATE.search(line.text):
            result.covered.append((line.raw, "always checked"))
        elif CONSISTENT.search(line.text) and not unread and not names_a_value(line):
            result.covered.append((line.raw, "no exact value given, so your baseline decides"))
        else:
            result.unknown.append(line.raw)
    return result
