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
}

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
        ("typed ->", re.compile(r"(?<!-)->")),
        ("typed =>", re.compile(r"(?<!=)=>")),
        ("→", re.compile("→")),
        ("⇒", re.compile("⇒")),
    ],
    "box symbol": [("□", re.compile("□")), ("❏", re.compile("❏"))],
    "placeholder": [(f"[{tag}]", re.compile(rf"[\[(]{tag}[\])]")) for tag in ("TBD", "TBI", "TBU")],
}


def occurrences(pattern: re.Pattern[str], text: str) -> list[re.Match[str]]:
    """Every match, but of two numbers with a hyphen only those that are a range, such as
    3-5 or 9:30-5. Not 2026-01, 978-3 or a phone number."""

    def counts(match: re.Match[str]) -> bool:
        first, hyphen, last = match[0].partition("-")
        if not (first and hyphen):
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


_NUMBER = r"(?!(?:19|20)\d\d\b)\d+"  # a year is part of the title
NUMBERING = [
    ("#1", re.compile(r" #\d+(\.\d+)?$")),
    ("- 1", re.compile(rf" [-\u2013\u2014] {_NUMBER}$")),
    ("(1)", re.compile(rf" ?\({_NUMBER}\)$")),
    ("1", re.compile(r"[^\d.:/-] \d{1,3}$")),
]
EXTENSION = re.compile(r"\.(docx?|xlsx?|pptx?)$", re.I)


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
    if name.endswith("*"):
        add("name marker", "*")
        name = name.rstrip("* ")
    numbering = next((label for label, pattern in NUMBERING if pattern.search(name)), "")
    if numbering:
        add("name numbering", numbering)
    title = re.sub(r" ?[-\u2013\u2014#(]* ?\d+(\.\d+)?\)?$", "", name) if numbering else name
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
