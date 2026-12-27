"""What a piece of text or a file name becomes. When there is more than one good answer,
or when only a person can know, the answer is None."""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache
from typing import NamedTuple

from drivenorm.facts import FileFacts
from drivenorm.text import (
    EXTENSION,
    GLUED,
    PATTERNS,
    keeps_together,
    name_marks,
    occurrences,
    scan_name,
    split_number,
)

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
NOTATION = re.compile(
    r"[λ∀∃∈¬∧∨⊢∴ℝℕℤ]|\b\w: ?\w+ ?(->|=>|→|⇒)"
    # A comment in a web page, a call, a statement, the type of a result, a key in a database
    r"|<!--|\w\(|;\s*$|\)\s*[-=]+>|[-=]+>\s*\w+:\s*$|[-=]+>>?\s*'"
)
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
    if check == "quotes":
        marks = [(c.start, text[c.start]) for c in sure] + [(s, text[s]) for s, _ in unsure]
        other, doubtful = _pairs(marks), {s for s, _ in unsure}
        half = [c for c in sure if other.get(c.start) in doubtful]
        sure = [c for c in sure if c not in half]
        unsure = sorted(unsure + [(c.start, c.end) for c in half])
    return sure, unsure


def _pairs(marks: Iterable[tuple[int, str]]) -> dict[int, int]:
    """For each curly mark the one that belongs to it: an opening one and the next closing one."""
    found: dict[int, int] = {}
    opened: int | None = None
    for at, mark in sorted(marks):
        if mark == "\u201c":
            opened = at
        elif mark == "\u201d" and opened is not None:
            found |= {opened: at, at: opened}
            opened = None
    return found


class Instance(NamedTuple):
    """One place that a person decides about. ``changes`` is empty if a program can't tell
    what belongs there. ``key`` stays the same when other places in the text are put right."""

    start: int
    changes: tuple[Change, ...]
    key: str


def instances(check: str, value: str, wanted: str, text: str) -> list[Instance]:
    """Every place in ``text`` that has ``value``, each on its own. Only the two marks around
    a quotation belong together: nobody wants one half of a pair."""
    sure, unsure = replacements(check, value, wanted, text)
    curly = [(c.start, c.new if text[c.start] == '"' else text[c.start]) for c in sure]
    other = _pairs(curly) if check == "quotes" else {}
    by_start = {c.start: c for c in sure}
    together = [
        [c, by_start[other[c.start]]] if c.start in other else [c]
        for c in sure
        if other.get(c.start, c.start) >= c.start
    ]
    after = changed(text, sure)

    def key(at: int) -> str:
        moved = sum(len(c.new) - (c.end - c.start) for c in sure if c.end <= at)
        return f"{after}@{at + moved}"

    found = [Instance(cs[0].start, tuple(cs), key(cs[0].start)) for cs in together]
    return sorted(found + [Instance(start, (), key(start)) for start, _ in unsure])


def nth(where: str, n: int, total: int) -> str:
    return f"{where}, place {n} of {total}" if total > 1 else where


def _word(text: str, start: int, end: int) -> str:
    """What stands around a place, up to the next space, without an arrow at the place."""
    near = text[max(0, start - 500) : start], text[end : end + 500]  # or a long text takes long
    before, after = re.search(r"\S*$", near[0]), re.match(r"\S*", near[1])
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
        if value.endswith(("-to-right mark", "-to-left mark")) and not re.search(r"[^\W\d_]", text):
            return None  # it turns signs or numbers around in a text of another direction
        return None if wanted or _on_purpose(text, at) else INVISIBLE.get(value)
    if check == "arrow":
        if value in ("typed <-", "typed <->") or wanted in ("typed <-", "typed <->"):
            return None  # it points the other way
        glued = text[at - 1 : at].isalnum() and re.match(r"([-=]+>|<-+>?)\w", text[at:])
        if glued or _is_code(text):
            return None  # p->next is code
        return ARROWS.get(wanted)
    if check == "box symbol":
        return wanted or None  # it may stand for a task, so it is not just removed
    return None


@lru_cache(maxsize=8)  # asked again for each arrow of a long text
def _is_code(text: str) -> bool:
    return bool(NOTATION.search(text) or CODE.search(TYPED_ARROW.sub("", text)))


def _on_purpose(text: str, at: int) -> bool:
    """A no-break space does a job where a line must not end, as French has it before ; : ! ?
    and inside « », and several at the start of a line indent it."""
    if text[at] not in "\u00a0\u202f\u2003":
        return False
    front = len(text) - len(text.lstrip())
    return keeps_together(text, at) or (front > 1 and at < front)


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
            "(1)": f" ({self.number})", "1": f" {self.number}", "- #1": f" - #{self.number}",
            GLUED: f"#{self.number}",
        }[self.numbering]  # fmt: skip
        return self.front + self.title + number + self.marker + self.extension


def _parts(name: str) -> Name:
    match = EXTENSION.search(name)
    extension = match[0] if match else ""
    name = name.removesuffix(extension)
    _, front, bare, marker = name_marks(name)
    label, title = split_number(bare)
    number = re.search(r"\d+(\.\d+)?(?=\)?$)", bare) if label else None
    return Name(title, label, number[0] if number else "", marker, extension, front)


_SEPARATOR = {"colon": ": ", "dash with spaces": " - "}
STATUS = frozenset({"TBD", "TBI", "TBU", "TODO", "TO DO", "TO-DO", "DRAFT", "WIP"})
NUMBERS = ("#1", "- 1", "(1)", "1", "- #1", GLUED)
_STYLE = {"Category: Title": "colon", "Category - Title": "dash with spaces", "Title": ""}


def _separated(title: str, wanted: str) -> str | None:
    """The one separator of a title, replaced. With two, it is not clear which is meant."""
    found = list(re.finditer(r"(?<=\S): (?=\S)| [-\u2013\u2014] ", title))
    if len(found) != 1:
        return None
    return title[: found[0].start()] + _SEPARATOR[wanted] + title[found[0].end() :]


def _without_mark(marks: str, value: str) -> str:
    """The marks before or after a title, without this one."""
    found = re.findall(r"\[[^\]]*\]|\([^)]*\)|\s+|.", marks)
    left = "".join(mark for mark in found if mark != value)
    return left if left.strip() else ""


def _unmarked(name: str, value: str) -> str | None:
    """Without a sign or a tag that says how far the work is. (USA), [Live] or the _ of
    __init__ can belong to the title, and so can the star of "Sagittarius A*"."""
    extension = EXTENSION.search(name)
    end = extension.start() if extension else len(name)
    _, front, title, back = name_marks(name[:end])
    star = value == "*" and not re.search(r"(^|\s)[^\W\d_]$", title)
    if not star and value.strip("[]()").upper() not in STATUS:
        return None
    return (_without_mark(front, value) + title + _without_mark(back, value) + name[end:]).strip()


def _renamed(name: str, check: str, value: str, wanted: str) -> str | None:
    if check == "name spacing":
        return re.sub(" +", " ", name.strip())
    parts = _parts(name)
    if check == "name extension":
        return name.removesuffix(parts.extension).rstrip()
    if check == "name marker":
        return _unmarked(name, value)
    if check == "name numbering":
        known = wanted in NUMBERS and parts.numbering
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
            or (numbering and numbering not in NUMBERS)
        ):
            return None
        title = _separated(parts.title, separator) if separator else parts.title
        return title and str(parts._replace(title=title, numbering=numbering))
    return None


def name_facts(name: str, google: bool) -> set[tuple[str, str]]:
    """Each (check, value) that a file of this name has because of its name."""
    facts = FileFacts("", name, "doc", "Google Doc" if google else "Word")
    scan_name(facts)
    return {(check, value) for check, values in facts.counts.items() for value in values}


def new_name(
    name: str, fixes: Iterable[tuple[str, str, str]], google: bool
) -> tuple[str, set[tuple[str, str]]]:
    """The name after every fix (check, value, wanted) that has one clear answer, and which
    fixes those were. Each fix has to do what it is for, or it is left to a person."""

    def shows(name: str) -> set[tuple[str, str]]:
        return name_facts(name, google)

    order = ["name spacing", "name extension", "name marker", "dash in name", "name separator",
             "name numbering", "name style"]  # fmt: skip
    done: set[tuple[str, str]] = set()
    for check, value, wanted in sorted(fixes, key=lambda f: order.index(f[0])):
        if (check, value) == ("name numbering", "1"):
            continue  # "Boeing 737" is not number 737 of anything
        if (check, value) not in shows(name):
            done.add((check, value))  # an earlier fix took care of it
            continue
        new = _renamed(name, check, value, wanted)
        if new and new.strip() and (check, value) not in shows(new):
            name = new
            done.add((check, value))
    return name, {fix for fix in done if fix not in shows(name)}
