"""What a piece of text or a file name becomes. When there is more than one good answer,
or when only a person can know, the answer is None."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from drivenorm.facts import FileFacts
from drivenorm.text import EXTENSION, NUMBERING, PATTERNS, name_marks, occurrences, scan_name

CHARACTERS = {
    "hyphen": "-",
    "em dash": "\u2014",
    "en dash": "\u2013",
    "minus sign": "\u2212",
    "non-breaking hyphen": "\u2011",
}
DASHES = "".join(CHARACTERS.values())
ARROWS = {
    "typed ->": "->",
    "typed =>": "=>",
    "typed ==>": "==>",
    "typed -->": "-->",
    "typed <-": "<-",
    "typed <->": "<->",
    "→": "→",
    "⇒": "⇒",
}
TYPED_ARROW = re.compile(r"<?[-=]+>|<-+")
# A function with its types, or a statement in logic: the arrow is part of the notation.
NOTATION = re.compile(r"[λ∀∃∈¬∧∨⊢∴ℝℕℤ]|\b\w: ?\w+ ?(->|=>|→|⇒)")
# Spaces that only look special become spaces: without one, two words would run together.
# "replacement character" is not here: it stands for a letter that was lost. Neither is
# "line separator": only a person sees whether a line should end there.
INVISIBLE = {
    "no-break space": " ",
    "narrow no-break space": " ",
    "zero-width space": "",
    "word joiner": "",
    "byte order mark": "",
    "soft hyphen": "",
    "zero-width non-joiner": "",
    "zero-width joiner": "",
    "left-to-right mark": "",
    "right-to-left mark": "",
    "em space": " ",
    "thin space": " ",
}
TEXT_CHECKS = frozenset({"dash", "quotes", "arrow", "box symbol", "hidden character"})


# In an address, a path or a piece of code, another character means something else.
ADDRESS = re.compile(r"[/\\@=<>{}]|www\.")
CODE = re.compile(r"[{}\\=]|\(\)|</|/>")


class Change(NamedTuple):
    """``text[start:end]`` becomes ``new``."""

    start: int
    end: int
    new: str


def changed(text: str, changes: Iterable[Change]) -> str:
    for c in sorted(changes, reverse=True):
        text = text[: c.start] + c.new + text[c.end :]
    return text


def replacements(
    check: str, value: str, wanted: str, text: str
) -> tuple[list[Change], list[tuple[int, int]]]:
    """Every place in ``text`` that has ``value``: what can be replaced without a guess,
    and where a person has to look. ``wanted`` is "" when there should be none."""
    pattern = next(p for label, p in PATTERNS[check] if label == value)
    code = check == "quotes" and wanted == "curly" and CODE.search(text)
    sure: list[Change] = []
    unsure: list[tuple[int, int]] = []
    for match in occurrences(pattern, text):
        start, end = match.span()
        if check == "dash":
            start += match[0].find("-") if value == "hyphen" else 0
            end = start + 1
        exact = check != "hidden character" and ADDRESS.search(_word(text, start, end))
        new = None if code or exact else _new(check, value, wanted, text, start)
        if new is None:
            unsure.append((start, end))
        else:
            sure.append(Change(start, end, new))
    if check == "quotes" and sum(text[c.start] == '"' for c in sure) != text.count('"'):
        half = [c for c in sure if text[c.start] == '"']  # never one half of a pair
        sure = [c for c in sure if c not in half]
        unsure = sorted(unsure + [(c.start, c.end) for c in half])
    return sure, unsure


def _word(text: str, start: int, end: int) -> str:
    """What stands around a place, up to the next space, without an arrow at the place."""
    before, after = re.search(r"\S*$", text[:start]), re.match(r"\S*", text[end:])
    assert before and after
    return before[0] + after[0]


def _new(check: str, value: str, wanted: str, text: str, at: int) -> str | None:
    if check == "dash":
        return _dash(value, wanted, text[:at], text[at + 1 :])
    if check == "quotes":
        if wanted == "straight":
            return '"' if text[at] in "\u201c\u201d" else "'"
        return _curly(text, at) if wanted == "curly" else None
    if check == "hidden character":
        return None if wanted or _on_purpose(text, at) else INVISIBLE.get(value)
    if check == "arrow":
        glued = text[at - 1 : at].isalnum() and re.match(r"([-=]+>|<-+>?)\w", text[at:])
        if glued or NOTATION.search(text) or CODE.search(TYPED_ARROW.sub("", text)):
            return None  # p->next is code
        return ARROWS.get(wanted)
    if check == "box symbol":
        return wanted or None  # it may stand for a task, so it is not just removed
    return None


def _on_purpose(text: str, at: int) -> bool:
    """A no-break space does a job where a line must not end, as French has it before ; : ! ?
    and inside « », and several at the start of a line indent it."""
    if text[at] not in "\u00a0\u202f\u2003":
        return False
    front = len(text) - len(text.lstrip())
    return (
        text[at + 1 :][:1] in tuple(";:!?»%€")
        or text[:at][-1:] == "«"
        or (front > 1 and at < front)
    )


def _dash(value: str, wanted: str, before: str, after: str) -> str | None:
    """A dash between words with no spaces around it must not become a hyphen just like that:
    "closed—take" is two thoughts and "closed-take" would be one word."""
    new = CHARACTERS.get(wanted)
    left, right = before[-1:], after[:1]
    if new is None or (left and left in DASHES) or (right and right in DASHES):
        return None
    if value == "non-breaking hyphen":
        return new if wanted == "hyphen" else None
    if value == "minus sign":
        plain = right.isdigit() or (left.isspace() and right.isspace())
        return new if wanted == "hyphen" and plain else None
    if wanted in ("minus sign", "non-breaking hyphen"):
        return None
    open_left, open_right = not left or left.isspace(), right.isspace()
    sum_ = before.rstrip()[-1:].isdigit() and after.lstrip()[:1].isdigit()
    if value == "hyphen" and sum_ and (open_left or open_right):
        return None  # 10 - 5
    if open_left and open_right:
        return new
    if open_left or open_right or not right:
        return None
    if left.isdigit() and right.isdigit():  # a range, such as 3–5
        return new if {value, wanted} == {"hyphen", "en dash"} else None
    if wanted != "hyphen" or not (left.isalnum() and right.isalnum()):
        return None  # next to a quotation mark or a bracket, a dash can mean many things
    return {"em dash": " - ", "en dash": new}.get(value)  # the second: Mon–Fri


def _curly(text: str, at: int) -> str | None:
    """Which way a quotation mark turns, where that is certain."""
    mark, before, after = text[at], text[:at][-1:], text[at + 1 :][:1]
    opens = (not before or before.isspace() or before in "([{") and after.strip() != ""
    closes = before.strip() != "" and (not after or not after.isalnum())
    if mark == "'":
        if before.isalpha() and after.isalpha():
            return "\u2019"
        return None  # 'tis, the '90s and James' can be read in two ways
    if text.count('"') % 2 or opens == closes or (before and before in "([{" and not after):
        return None
    first = text[:at].count('"') % 2 == 0
    if first != opens:
        return None
    return "\u201c" if opens else "\u201d"


class Name(NamedTuple):
    """The parts of a file name, read in the same way as ``scan_name`` reads them."""

    title: str
    numbering: str
    number: str
    marker: str
    extension: str
    front: str = ""

    def __str__(self) -> str:
        number = {
            "": "", "#1": f" #{self.number}", "- 1": f" - {self.number}",
            "(1)": f" ({self.number})", "1": f" {self.number}",
        }[self.numbering]  # fmt: skip
        return self.front + self.title + number + self.marker + self.extension


def _parts(name: str) -> Name:
    match = EXTENSION.search(name)
    extension = match[0] if match else ""
    name = name.removesuffix(extension)
    _, front, bare, marker = name_marks(name)
    for label, pattern in NUMBERING:
        found = pattern.search(bare)
        if found:
            number = re.search(r"\d+(\.\d+)?(?=\)?$)", bare)
            assert number
            title = re.sub(r" ?[-\u2013\u2014#(]* ?\d+(\.\d+)?\)?$", "", bare)
            return Name(title, label, number[0], marker, extension, front)
    return Name(bare, "", "", marker, extension, front)


_SEPARATOR = {"colon": ": ", "dash with spaces": " - "}
_STYLE = {"Category: Title": "colon", "Category - Title": "dash with spaces", "Title": ""}


def _separated(title: str, wanted: str) -> str | None:
    """The one separator of a title, replaced. With two, it is not clear which is meant."""
    found = list(re.finditer(r"(?<=\S): (?=\S)| [-\u2013\u2014] ", title))
    if len(found) != 1:
        return None
    return title[: found[0].start()] + _SEPARATOR[wanted] + title[found[0].end() :]


def _without_mark(marks: str, value: str) -> str:
    """The marks before or after a title, without this one."""
    left = marks.replace(value, "")
    return left if left.strip() else ""


def _renamed(name: str, check: str, value: str, wanted: str) -> str | None:
    if check == "name spacing":
        return re.sub(" +", " ", name.strip())
    parts = _parts(name)
    if check == "name extension":
        return str(parts._replace(extension="")).rstrip()
    if check == "name marker":
        return str(parts._replace(
            front=_without_mark(parts.front, value), marker=_without_mark(parts.marker, value)
        )).strip()  # fmt: skip
    if check == "name numbering":
        # "Boeing 737" is not number 737 of anything.
        known = wanted in ("#1", "- 1", "(1)", "1") and parts.numbering not in ("", "1")
        return str(parts._replace(numbering=wanted)) if known else None
    if check == "name separator":
        title = _separated(parts.title, wanted) if wanted in _SEPARATOR else None
        return title and str(parts._replace(title=title))
    if check == "dash in name":
        sure, unsure = replacements("dash", value, wanted, name)
        return changed(name, sure) if sure and not unsure else None
    if check == "name style":
        style, _, numbering = wanted.partition("Title")
        style, numbering = f"{style}Title", numbering.strip()
        separator = _STYLE.get(style)
        old = re.search(r"(?<=\S): (?=\S)| [-\u2013\u2014] ", parts.title)
        # A missing category or number is something only a person can add.
        if (
            separator is None
            or bool(separator) != bool(old)
            or bool(numbering) != bool(parts.numbering)
            or (parts.numbering == "1" and numbering != "1")
        ):
            return None
        title = _separated(parts.title, separator) if separator else parts.title
        return title and str(parts._replace(title=title, numbering=numbering))
    return None


def new_name(
    name: str, fixes: Iterable[tuple[str, str, str]], google: bool
) -> tuple[str, set[tuple[str, str]]]:
    """The name after every fix (check, value, wanted) that has one clear answer, and which
    fixes those were. Each fix has to do what it is for, or it is left to a person."""

    def shows(name: str) -> set[tuple[str, str]]:
        facts = FileFacts("", name, "doc", "Google Doc" if google else "Word")
        scan_name(facts)
        return {(check, value) for check, values in facts.counts.items() for value in values}

    order = ["name spacing", "name extension", "name marker", "dash in name", "name separator",
             "name numbering", "name style"]  # fmt: skip
    done: set[tuple[str, str]] = set()
    for check, value, wanted in sorted(fixes, key=lambda f: order.index(f[0])):
        if (check, value) not in shows(name):
            done.add((check, value))  # an earlier fix took care of it
            continue
        new = _renamed(name, check, value, wanted)
        if new and new.strip() and (check, value) not in shows(new):
            name = new
            done.add((check, value))
    return name, {fix for fix in done if fix not in shows(name)}
