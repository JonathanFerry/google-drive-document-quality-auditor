"""Facts that come from text alone: dashes, quotes, hidden characters, tags, names."""

from __future__ import annotations

import re

from drivenorm.facts import FileFacts, snippet_around

HIDDEN = {
    "\u00a0": "no-break space",
    "\u202f": "narrow no-break space",
    "\u200b": "zero-width space",
    "\u2060": "word joiner",
    "\ufeff": "byte order mark",
    "\ufffd": "replacement character",
    "\u00ad": "soft hyphen",
    "\u200c": "zero-width non-joiner",
    "\u200d": "zero-width joiner",
    "\u200e": "left-to-right mark",
    "\u200f": "right-to-left mark",
    "\u2003": "em space",
    "\u2009": "thin space",
    "\u2028": "line separator",
}
_LATIN = "\u024f"  # the last letter of the Latin blocks
_NO_SPACES = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff]")  # Thai, Lao, Burmese, Khmer
_RIGHT_TO_LEFT = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")

# Every pattern is matched against one paragraph or one cell at a time.
_VALUE = r"\d+(?:[.:,]\d+)*"
PATTERNS: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    "dash": [
        ("em dash", re.compile("\u2014")),
        ("en dash", re.compile("\u2013")),
        ("minus sign", re.compile("\u2212")),
        ("non-breaking hyphen", re.compile("\u2011")),
        # Only a hyphen that does a dash's work: between spaces, or in a range. See occurrences.
        ("hyphen", re.compile(rf"(?<=\S )-(?= )|(?<![\w.:,/-]){_VALUE}-{_VALUE}(?![\w/-]|[.,]\d)")),
    ],
    "quotes": [
        ("curly", re.compile("[\u2018\u2019\u201c\u201d]")),
        ("straight", re.compile("(?<!\\d)[\"']")),  # 6' and 5" are feet and inches
    ],
    "hidden character": [(label, re.compile(char)) for char, label in HIDDEN.items()],
    "arrow": [
        ("typed ->", re.compile(r"(?<![-<])->")),
        ("typed =>", re.compile(r"(?<![=<])=>")),
        ("typed ==>", re.compile(r"(?<![=<])==+>")),
        ("typed -->", re.compile(r"(?<![-<!])--+>")),
        ("typed <-", re.compile(r"<-(?![-\d>])")),
        ("typed <->", re.compile(r"<->")),
        ("→", re.compile("→")),
        ("⇒", re.compile("⇒")),
    ],
    "box symbol": [("□", re.compile("□")), ("❏", re.compile("❏"))],
    "placeholder": [(f"[{tag}]", re.compile(rf"[\[(]{tag}[\])]")) for tag in ("TBD", "TBI", "TBU")],
}


def keeps_together(text: str, at: int) -> bool:
    """Does this space keep a sign or a number from moving to the next line? French has it
    before ; : ! ? and inside « », and many languages in 10 000 and 20 °C."""
    before, after = text[:at][-1:], text[at + 1 :][:1]
    return (
        after in tuple(";:!?»›%€$£°")
        or before in tuple("«‹€$£")
        or (before.isdigit() and after.isdigit())
    )


def _belongs(text: str, at: int) -> bool:
    """Is this hidden character part of how a language is written, or of an emoji?"""
    char, before, after = text[at], text[:at][-1:], text[at + 1 :][:1]
    if char in "\u200c\u200d":
        return any(c > _LATIN and not c.isspace() and c not in HIDDEN for c in (before, after))
    if char == "\u200b":
        return bool(_NO_SPACES.match(before) or _NO_SPACES.match(after))
    if char in "\u200e\u200f":
        return _RIGHT_TO_LEFT.search(text) is not None
    if char in "\u00a0\u202f" and keeps_together(text, at):
        return True
    return char == "\u2009" and before.isdigit()  # 10 000 and 5 kg


def occurrences(pattern: re.Pattern[str], text: str) -> list[re.Match[str]]:
    """Every match, but of two numbers with a hyphen only those that are a range, such as
    3-5 or 9:30-5. Not 2026-01, 978-3 or a phone number."""

    def counts(match: re.Match[str]) -> bool:
        if match[0] in HIDDEN:
            return not _belongs(text, match.start())
        first, hyphen, last = match[0].partition("-")
        if not (first[:1].isdigit() and hyphen):
            return True
        if ":" in match[0]:  # hours, and 9:30-5:00 is a range too
            return True
        first, last = first.replace(",", ""), last.replace(",", "")
        if max(first.count("."), last.count(".")) > 1 or re.match(r"0\d", last):
            return False
        if re.fullmatch(r"\d{4}-\d\d", f"{first}-{last}"):  # 1990-95, but 2010-12 may be a month
            return int(last) > max(12, int(first[2:]))
        phone = len(first) == 3 and len(last) == 4 and not first.endswith("0")
        return float(first) < float(last) and not phone

    return [m for m in pattern.finditer(text) if counts(m)]


def scan_text(facts: FileFacts, text: str, where: str) -> None:
    facts.saw(where, text)
    for feature, patterns in PATTERNS.items():
        for value, pattern in patterns:
            found = occurrences(pattern, text)
            if found:
                facts.add(
                    feature,
                    value,
                    len(found),
                    where=where,
                    snippet=snippet_around(text, found[0].start()),
                )


# A line of characters that stands for a rule: ---, ===, * * *
# Not ___, which is a place to write in.
TYPED_LINE = re.compile(r"\s*([-=*~#\u2013\u2014\u2500\u2501\u2550])(\s?\1){2,}\s*")
# The empty and ticked boxes are here too. A real checklist of Google has no such sign.
_SURE_BULLET = re.compile(r"\s*([•●○◦▪▫■◆◇❖➢➤►▶‣⁃·☐☑☒▢◻◼❑❒])\s+\S")
# These also start a line for other reasons, so one alone is no list.
_MAYBE_BULLET = re.compile(r"\s*(?:([o✓✔])\s+\S|([-*+\u2013])\s+[^\s\d])")


class TypedBullets:
    """Lines that start with a bullet somebody typed, instead of being in a list."""

    def __init__(self, facts: FileFacts) -> None:
        self.facts = facts
        self.run: list[tuple[str, str, str, str]] = []

    def paragraph(self, text: str, where: str, in_list: bool = False) -> None:
        sure = None if in_list else _SURE_BULLET.match(text)
        maybe = None if in_list else _MAYBE_BULLET.match(text)
        if maybe:
            self.run.append((maybe[1] or maybe[2], where, text, self.facts.here))
            return
        self.end()
        if sure:
            self.facts.add("typed bullet", sure[1], where=where, snippet=text)

    def end(self) -> None:
        for symbol, where, text, anchor in self.run if len(self.run) > 1 else ():
            self.facts.add("typed bullet", symbol, where=where, snippet=text, anchor=anchor)
        self.run = []


_NUMBER = r"(?!(?:19|20)\d\d\b)\d+"  # a year is part of the title
GLUED = "#1 without a space"
NUMBERING = [
    ("- #1", re.compile(r" ?[-\u2013\u2014] ?#\d+(\.\d+)?$")),
    ("#1", re.compile(r" #\d+(\.\d+)?$")),
    (GLUED, re.compile(r"(?<=[^\W_])(?<!\b[CF])#\d+(\.\d+)?$")),  # "C#7" is a language
    ("- 1", re.compile(rf" [-\u2013\u2014] {_NUMBER}$")),
    ("(1)", re.compile(rf" ?\({_NUMBER}\)$")),
]
# "Unit 1", "Boeing 737" and "Windows 11": the number belongs to the title. It only counts as
# numbering for a person whose own rules speak of plain numbers. See compare.
PLAIN_NUMBER = re.compile(r"(?<=[^\d.:/-]) \d{1,3}$")
EXTENSION = re.compile(r"\.(docx?|xlsx?|pptx?)$", re.I)
# Signs and tags around a title. They can go without touching the title.
_TAG = r"\[[A-Za-z][^\[\]]{0,19}\]|\([A-Z]{2,5}\)"
_FRONT = re.compile(rf"([*~^_!]+|{_TAG})\s*")
_BACK = re.compile(rf"\s*(?:([*~^_]+)|(?<=\s)({_TAG})|(\[[A-Za-z][^\[\]]{{0,19}}\]))$")
# These may well belong to the title, so only a person can take them away.
MARK_WORDS = re.compile(
    r"^(copy of) |[ _-](copy|draft|wip|to-?do|te?mp|backup|bak|v\d+(?:\.\d+)*)$", re.I
)


def split_number(title: str) -> tuple[str, str]:
    """How the number at the end is written, or "", and the title without it."""
    for label, pattern in NUMBERING:
        if found := pattern.search(title):
            return label, title[: found.start()]
    return "", title


def name_marks(name: str) -> tuple[list[str], str, str, str]:
    """(marks, what stands before the title, the title, what stands after it)"""
    marks, start, end = [], 0, len(name)
    while (m := _BACK.search(name[start:end])) and m.start() > 0:
        found = m[1] or m[2] or m[3]
        marks.append(found[0] if m[1] else found)
        end = start + m.start()
    while (m := _FRONT.match(name[start:end])) and m.end() < end - start:
        marks.append(m[1] if m[1][0] in "[(" else m[1][0])
        start += m.end()
    return marks, name[:start], name[start:end], name[end:]


def bare_name(name: str) -> str:
    """Without what stands around the title: spaces, an extension, marks."""
    return name_marks(EXTENSION.sub("", re.sub(" +", " ", name.strip())))[2]


def scan_name(facts: FileFacts) -> None:
    def add(feature: str, value: str) -> None:
        facts.add(feature, value, where="file name", snippet=facts.name)

    name = facts.name
    if name != name.strip() or "  " in name:
        add("name spacing", "extra spaces")
    name = re.sub(" +", " ", name.strip())  # the rest of the name says the same without them
    extension = EXTENSION.search(name)
    if extension:
        if facts.is_google:  # a real Word file is supposed to end in .docx
            add("name extension", extension[0].lower())
        name = name[: extension.start()]
    marks, _, name, _ = name_marks(name)
    word = MARK_WORDS.search(name)
    said = [re.sub(r"[\d.]+$", " and a number", (word[1] or word[2]).lower())] if word else []
    for mark in (*marks, *said):
        add("name marker", mark)
    numbering, title = split_number(name)
    if numbering:
        add("name numbering", numbering)
    separator = ""
    if re.search(r"\S: \S", title):
        separator = "colon"
        add("name separator", "colon")
    elif re.search(r" [-\u2013\u2014] ", title):
        separator = "dash"
        add("name separator", "dash with spaces")
    for label, pattern in PATTERNS["dash"]:
        if occurrences(pattern, name):
            add("dash in name", label)
    style = {"colon": "Category: Title", "dash": "Category - Title", "": "Title"}[separator]
    add("name style", f"{style} {numbering}".strip())
