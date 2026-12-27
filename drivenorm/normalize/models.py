"""One file as Google returns it, for changing it.

A model answers four questions. Where is a value (``spots``)? What does the file hold now
(``fingerprint``)? What will it hold after these edits, and nothing else (``expected``)?
Which requests make them (``requests``)? The answer to the third is worked out before
anything is written, and compared with the file afterwards.

Google counts positions in UTF-16 units, so an emoji takes two.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, NamedTuple

from drivenorm.colors import from_google
from drivenorm.normalize.words import TEXT_CHECKS, Change, changed, instances, nth
from drivenorm.readers import LONG_HEADING, gdoc, gslides
from drivenorm.text import PATTERNS

Json = dict[str, Any]
SHOWN = 160  # characters of a paragraph shown before and after a change


class Edit(NamedTuple):
    """In the container ``at``, from ``start`` to ``end``: ``before`` becomes ``after``."""

    what: str  # "text", or the check whose look is set, such as "font"
    at: str
    start: int
    end: int
    before: str
    after: str


@dataclass(frozen=True)
class Spot:
    """Where a value is, and the edits that change it. Without edits it is work for a
    person, and ``reason`` says why."""

    where: str
    now: str
    then: str
    edits: tuple[Edit, ...] = ()
    reason: str = ""
    count: int = 1
    content: str = ""  # what a rejection is remembered for
    anchor: str = ""  # the end of a link that opens the file here, if Google has one


def digest(data: Any) -> str:
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def clipped(text: str, around: int) -> str:
    """At most SHOWN characters, with the one at ``around`` among them."""
    start = max(0, min(around - SHOWN // 2, len(text) - SHOWN))
    piece = text[start : start + SHOWN]
    return ("…" if start else "") + piece + ("…" if start + SHOWN < len(text) else "")


def shown(text: str, changes: Sequence[Change]) -> tuple[str, str]:
    """The text before and after, cut to the same piece. With changes further apart than
    fits, the whole text is shown, because every change has to be seen to be approved."""
    if len(text) <= SHOWN or changes[-1].end - changes[0].start > SHOWN // 2:
        return text, changed(text, changes)
    start = max(0, min(changes[0].start - SHOWN // 4, len(text) - SHOWN))
    end = start + SHOWN
    moved = [Change(c.start - start, c.end - start, c.new) for c in changes]
    front, back = "…" if start else "", "…" if end < len(text) else ""
    piece = text[start:end]
    return front + piece + back, front + changed(piece, moved) + back


def rgb(color: str) -> Json:
    """#rrggbb as Google writes it."""
    channels = zip(("red", "green", "blue"), (1, 3, 5), strict=True)
    return {"rgbColor": {name: int(color[i : i + 2], 16) / 255 for name, i in channels}}


def number(value: str) -> float:
    """The number in "12 pt". Google writes 12 and not 12.0, and so does this."""
    return _plain(float(value.partition(" ")[0]))


def _plain(size: float) -> float:
    """Google's numbers can be a hair off, such as 114.99999."""
    size = round(size, 2)
    return int(size) if size == int(size) else size


def shifted(edits: Iterable[Edit], done: Iterable[Edit]) -> list[Edit] | None:
    """Edits that are still to be made, after ``done`` moved the text around them. None:
    one of them touches what was changed, so it has to be proposed anew."""
    moves = [e for e in done if e.what == "text"]
    result = []
    for edit in edits:
        start, end = edit.start, edit.end
        for m in moves:
            if m.at != edit.at:
                continue
            by = units(m.after) - (m.end - m.start)
            inside = max(m.start, edit.start) < min(m.end, edit.end)
            whole = edit.start <= m.start and m.end <= edit.end
            if inside and (edit.what == "text" or not whole):
                return None
            if m.end <= edit.start and m.start < edit.start:
                start += by
            if m.end <= edit.end and m.start < edit.end:
                end += by
        result.append(edit._replace(start=start, end=end))
    return result


def clashes(edits: Sequence[tuple[str, Edit]]) -> set[str]:
    """Of edits with an owner each: the owners whose edits get in each other's way."""
    bad: set[str] = set()
    ordered = sorted(edits, key=lambda e: (e[1].at, e[1].start, e[1].end))
    open_: list[tuple[str, Edit]] = []
    for owner, edit in ordered:
        open_ = [(o, e) for o, e in open_ if e.at == edit.at and e.end > edit.start]
        for other, e in open_:
            if other != owner and e.what == edit.what:
                bad |= {owner, other}
        open_.append((owner, edit))
    return bad


# -- documents and presentations ---------------------------------------------------------


UNSURE = "what belongs here is not certain enough for a program"
# Work for a person of which each place is known.
LISTED = frozenset({"placeholder", "long heading", "error cell"})
MOST_PLACES = 2000  # characters
MARK = "[…]"
MONOSPACED = re.compile(r"\b(Mono|Code|Courier|Consolas|Inconsolata|Menlo|Monaco|Cousine)\b")


def enough(places: Iterable[str]) -> str:
    """All places, or as many as a person would ever read."""
    said = ""
    places = list(places)
    for n, place in enumerate(places):
        if len(said) + len(place) > MOST_PLACES:
            return f"{said} and {len(places) - n:,} more"
        said += (", " if said else "") + place
    return said


def _places(places: Sequence[str]) -> str:
    """Every place, with neighbors as "paragraph 3 to 9"."""
    found: list[tuple[str, int, int]] = []
    for place in dict.fromkeys(places):
        label, _, last = place.rpartition(" ")
        n = int(last) if last.isdigit() else -1
        if n >= 0 and found and found[-1][0] == label and found[-1][2] == n - 1:
            found[-1] = (label, found[-1][1], n)
        else:
            found.append((label if n >= 0 else place, n, n))
    return enough(
        label if first < 0 else f"{label} {first}" + (f" to {last}" if last > first else "")
        for label, first, last in found
    )


def starts(text: str) -> str:
    """The first words, to recognize a place by."""
    text = " ".join(text.split())
    return f" (“{text[:40]}{'…' if len(text) > 40 else ''}”)" if text else ""


def telling(spots: Sequence[Spot]) -> list[str]:
    """What a rejection of each spot is remembered by: its text and, if the same text is
    there more than once, which of how many. With another number of them nobody can say
    which is which, so then all are proposed again."""
    total, seen = Counter(s.content for s in spots), Counter[str]()
    result = []
    for s in spots:
        seen[s.content] += 1
        result.append(told(s.content, total[s.content], seen[s.content]))
    return result


def told(content: str, total: int, nth: int) -> str:
    # A line break inside a paragraph is another character in Word than in Google Docs.
    return digest([content.replace("\v", "\n"), total, nth])


class Unit(NamedTuple):
    """One position in a text."""

    char: str  # "" for the second half of an emoji and for places without text
    own: str = ""  # the look set on it, as JSON
    context: int = -1  # where the rest of its look comes from


@dataclass
class Paragraph:
    at: str
    where: str
    text: str
    index: list[int]  # the position of each character
    runs: list[tuple[int, int]]  # first and last position of each piece of one look
    normal: bool = True  # body text, not a heading
    look: bool = True  # is its look anyone's choice?
    fixed: str = ""  # why it cannot be changed
    anchor: str = ""  # see Spot


@dataclass
class TextModel:
    # What is still read of the style of a paragraph without words, where that is less.
    BLANK: ClassVar[str] = ""
    boxes: dict[str, list[Unit]] = field(default_factory=dict)
    contexts: list[list[Json]] = field(default_factory=list)
    paragraphs: list[Paragraph] = field(default_factory=list)
    spacing: dict[str, Json] = field(default_factory=dict)  # "box start": paragraph style
    titles: dict[str, str] = field(default_factory=dict)  # of tabs
    # Headings without words: (box, start, end, where, what is in it, style, are there spaces)
    blanks: list[tuple[str, int, int, str, str, str, bool, str]] = field(default_factory=list)
    rest: Any = None  # everything that no edit touches
    revision: str = ""
    blocked: str = ""  # why nothing in this file can be changed

    # -- reading ------------------------------------------------------------------------

    def put(self, at: str, start: int, end: int, text: str, own: Json, context: int) -> None:
        """Text, or the JSON of something else, at these positions."""
        box = self.boxes.setdefault(at, [])
        if start < len(box) or end < start:
            self.blocked = "its positions are not as expected"
            return
        box += [Unit("")] * (start - len(box))
        look = json.dumps(own, sort_keys=True)
        for char in text:
            box += [Unit(char, look, context)] + [Unit("")] * (units(char) - 1)
        if len(box) != end:
            self.blocked = "its positions are not as expected"

    def put_other(self, at: str, start: int, end: int, thing: Json) -> None:
        box = self.boxes.setdefault(at, [])
        if start < len(box) or end < start:
            self.blocked = "its positions are not as expected"
            return
        box += [Unit("")] * (start - len(box))
        box += [Unit(json.dumps(thing, sort_keys=True), "", -2)] + [Unit("")] * (end - start - 1)

    def style(self, unit: Unit, key: str) -> Any:
        own = json.loads(unit.own or "{}")
        for source in (own, *self.contexts[unit.context]):
            if source.get(key):
                return source[key]
        return None

    def look(self, own: str, context: int) -> Json:
        """The look as it is seen, wherever each part of it is set. Google moves a setting
        that is the same as the paragraph's into "inherited"."""
        merged: Json = {}
        for source in (*reversed(self.contexts[context]), json.loads(own or "{}")):
            merged |= source
        font = merged.pop("weightedFontFamily", None) or {}
        family = merged.pop("fontFamily", None)
        merged["font"] = [font.get("fontFamily") or family, font.get("weight") or 400]
        if "fontSize" in merged:
            size = (merged["fontSize"] or {}).get("magnitude")
            merged["fontSize"] = size and _plain(size)
        for key in ("foregroundColor", "backgroundColor"):
            if key in merged:
                merged[key] = from_google(merged[key]) or merged[key]
        nothing: tuple[Any, ...] = (None, False, {}, "NONE", "BASELINE_OFFSET_UNSPECIFIED")
        return {k: v for k, v in merged.items() if v not in nothing}

    # -- finding ------------------------------------------------------------------------

    def spots(self, check: str, value: str, wanted: str) -> list[Spot]:
        if self.blocked:
            return [Spot("", value, wanted, reason=self.blocked)]
        if check in TEXT_CHECKS:
            return list(self._texts(check, value, wanted))
        if check == "tab name":
            return [
                Spot("tab name", value, wanted, (Edit(check, at, 0, 0, title, wanted),),
                     content=title)
                for at, title in self.titles.items()
                if title == value and len(self.titles) == 1
            ]  # fmt: skip
        if check == "several tab names":
            return list(self._tab_names(value, wanted))
        if check == "heading without text":
            return list(self._headings(value))
        if check in LISTED:
            return list(self._to_do(check, value))
        return self._looks(check, value, wanted)

    def _tab_names(self, value: str, wanted: str) -> Iterator[Spot]:
        """Only one tab can have a name, so it goes to the first, if no other has it."""
        for n, (at, title) in enumerate(self.titles.items()):
            if title != value:
                continue
            where, why = f"tab {n + 1} of {len(self.titles)}", ""
            if wanted in self.titles.values():
                why = f"another tab of this document is already called '{wanted}'"
            elif n:
                why = "two tabs must not get the same name, and an earlier one could get this one"
            edits = () if why else (Edit("tab name", at, 0, 0, title, wanted),)
            yield Spot(where, value, "" if why else wanted, edits, why, content=f"{n} {title}",
                       anchor=f"?tab={at}" if at else "")  # fmt: skip

    def _headings(self, value: str) -> Iterator[Spot]:
        for at, start, end, where, what, style, spaces, anchor in self.blanks:
            if what != value:
                continue
            now = f"{what}, set as {style.replace('_', ' ').capitalize()}"
            if what == "typed line" or spaces:
                why = f"its {'spaces' if spaces else 'characters'} would change their look with it"
                yield Spot(where, now, "", (), why, content=now, anchor=anchor)
                continue
            edit = Edit("heading without text", at, start, end, style, "NORMAL_TEXT")
            yield Spot(where, now, f"{what}, set as Normal text", (edit,), content=now,
                       anchor=anchor)  # fmt: skip

    def _texts(self, check: str, value: str, wanted: str) -> Iterator[Spot]:
        for p in self.paragraphs:
            found = instances(check, value, wanted, p.text)
            for n, (start, changes, key) in enumerate(found, 1):
                where = nth(p.where, n, len(found))
                if changes and not p.fixed and all(self._can_replace(p, c) for c in changes):
                    now, then = shown(*self._with_marks(p, list(changes)))
                    edits = tuple(
                        Edit("text", p.at, p.index[c.start], p.index[c.end - 1] + 1,
                             p.text[c.start : c.end], c.new)
                        for c in changes
                    )  # fmt: skip
                    yield Spot(where, now, then, edits, content=key, anchor=p.anchor)
                else:
                    yield Spot(where, clipped(p.text, start), "", (), p.fixed or UNSURE,
                               content=key, anchor=p.anchor)  # fmt: skip

    def _to_do(self, check: str, value: str) -> Iterator[Spot]:
        """Each place that has something for a person to put right."""
        pattern = next((p for label, p in PATTERNS.get(check, []) if label == value), None)
        for p in self.paragraphs:
            if check == "long heading":
                found = [0] if not p.normal and len(p.text) > LONG_HEADING else []
            else:
                found = [m.start() for m in pattern.finditer(p.text)] if pattern else []
            for n, start in enumerate(found, 1):
                yield Spot(nth(p.where, n, len(found)), clipped(p.text, start), "", (),
                           "for you to say", content=f"{p.text}@{n}", anchor=p.anchor)  # fmt: skip

    @staticmethod
    def _with_marks(p: Paragraph, changes: list[Change]) -> tuple[str, list[Change]]:
        """For showing: a picture, a date chip and the like are not text, but they are there."""
        text, moved = p.text, changes
        for i in range(len(p.text) - 1, 0, -1):
            if p.index[i] - p.index[i - 1] > units(p.text[i - 1]):
                text = text[:i] + MARK + text[i:]
                moved = [Change(c.start + len(MARK), c.end + len(MARK), c.new)
                         if c.start >= i else c for c in moved]  # fmt: skip
        return text, moved

    def _can_replace(self, p: Paragraph, change: Change) -> bool:
        """Its characters stand next to each other, and not in code or at the edge of a
        link: new text there might fall outside the link."""
        places = p.index[change.start : change.end]
        if places[-1] - places[0] != units(p.text[change.start : change.end - 1]):
            return False
        if MONOSPACED.search(self.values(p, places[0])["font"]):
            return False
        box = self.boxes[p.at]
        looks = [box[i] for i in range(max(places[0] - 1, 0), min(places[-1] + 2, len(box)))]
        links = {json.dumps(json.loads(u.own or "{}").get("link")) for u in looks if u.char}
        return len(links) <= 1

    def _looks(self, check: str, value: str, wanted: str) -> list[Spot]:
        """Each stretch of text that looks like this, from where it starts to where another
        look begins. A heading has no body text size, so it doesn't end a stretch of one."""
        found: list[tuple[bool, list[tuple[Paragraph, Edit, str]]]] = []
        page, going = "", False
        for p, start, end, has in self._pieces(check):
            if has is None and check in ("body text size", "line spacing"):
                continue
            if has != value:
                going = False
                continue
            stuck = check != "line spacing" and not wanted and self._still_colored(
                self.boxes[p.at][start], check, value)  # fmt: skip
            if not going or page != self._page(p) or found[-1][0] != stuck:
                found.append((stuck, []))
            going, page = True, self._page(p)
            text = "".join(u.char for u in self.boxes[p.at][start:end])
            found[-1][1].append((p, Edit(check, p.at, start, end, value, wanted), text))
        spots = []
        for stuck, pieces in found:
            text = "".join(t for _, _, t in pieces)
            first = "".join(t for p, _, t in pieces if p is pieces[0][0])
            where = _places([p.where for p, _, _ in pieces]) + starts(first)
            why = "the color comes from the style of its paragraph" if stuck else ""
            spots.append(Spot(
                where, value, "" if stuck else wanted, () if stuck else tuple(
                    e for _, e, _ in pieces), why, len(pieces), text, pieces[0][0].anchor,
            ))  # fmt: skip
        return spots

    def _pieces(self, check: str) -> Iterator[tuple[Paragraph, int, int, str | None]]:
        """(paragraph, first position, last position, what it has for this check)"""
        for p in self.paragraphs:
            if check == "line spacing":
                known = p.normal and bool(self.spacing.get(f"{p.at} {p.index[0]}"))
                has = self._spacing(f"{p.at} {p.index[0]}") if known else None
                yield p, p.index[0], p.index[-1] + units(p.text[-1]), has
                continue
            for start, end in p.runs if p.look and not p.fixed else ():
                yield p, start, end, self.values(p, start).get(check)

    def _page(self, p: Paragraph) -> str:
        """What a stretch of one look does not go beyond."""
        return p.at

    def _still_colored(self, unit: Unit, check: str, value: str) -> bool:
        """Without a color of its own, would the text still have one?"""
        if check not in ("text color", "link color"):
            return False
        bare = self._dressed(unit, Edit(check, "", 0, 0, value, ""))
        return from_google(self.style(unit._replace(own=bare), "foregroundColor")) is not None

    def _spacing(self, key: str) -> str:
        return f"{(self.spacing[key].get('lineSpacing') or 100) / 100:g}"

    def values(self, p: Paragraph, at: int) -> dict[str, str]:
        """What a reader says about the look at this position."""
        unit = self.boxes[p.at][at]
        font = self.style(unit, "weightedFontFamily") or {}
        found = {"font": font.get("fontFamily") or self.style(unit, "fontFamily") or "Arial"}
        if p.normal:
            size = (self.style(unit, "fontSize") or {}).get("magnitude", gdoc.DEFAULT_SIZE)
            found["body text size"] = f"{size:g} pt"
        own = json.loads(unit.own or "{}")
        color = from_google(self.style(unit, "foregroundColor"))
        if "link" in own:
            found["link color"] = color or "no color set"
        elif color:
            found["text color"] = color
        highlight = from_google(own.get("backgroundColor"))
        if highlight:
            found["highlight color"] = highlight
        return found

    # -- what will be -------------------------------------------------------------------

    @property
    def fingerprint(self) -> str:
        return self.expected([])

    def expected(self, edits: Iterable[Edit]) -> str:
        """The fingerprint of this file after these edits and nothing else. The look of
        line ends is left out, because Google may extend a change to them."""
        boxes = {at: list(box) for at, box in self.boxes.items()}
        spacing, titles = copy.deepcopy(self.spacing), dict(self.titles)
        moves = []
        for e in edits:
            if e.what == "text":
                moves.append(e)
            elif e.what == "tab name":
                titles[e.at] = e.after
            elif e.what == "line spacing":
                spacing[f"{e.at} {e.start}"]["lineSpacing"] = _plain(number(e.after) * 100)
            elif e.what == "heading without text":
                spacing[f"{e.at} {e.start}"]["namedStyleType"] = e.after
            else:
                box = boxes[e.at]
                for i in range(e.start, e.end):
                    if box[i].context >= 0:
                        box[i] = box[i]._replace(own=self._dressed(box[i], e))
        for e in sorted(moves, key=lambda e: (e.at, e.start), reverse=True):
            box = boxes[e.at]
            first = box[e.start]
            new = [u for c in e.after for u in (first._replace(char=c),)]
            box[e.start : e.end] = new
        for p in self.paragraphs if self.BLANK else ():
            mine = [e for e in moves if e.at == p.at and p.index[0] <= e.start <= p.index[-1]]
            left = "".join(c for i, c in zip(p.index, p.text, strict=False)
                           if not any(e.start <= i < e.end for e in mine))  # fmt: skip
            if mine and not (left + "".join(e.after for e in mine)).strip():
                key = f"{p.at} {p.index[0]}"
                spacing[key] = {self.BLANK: spacing[key].get(self.BLANK, "NORMAL_TEXT")}
        looks: dict[tuple[str, int], str] = {}

        def seen(u: Unit) -> list[str]:
            if u.context < 0 or u.char == "\n":
                return [u.char, ""]
            key = (u.own, u.context)
            if key not in looks:
                looks[key] = json.dumps(self.look(*key), sort_keys=True)
            return [u.char, looks[key]]

        return digest(
            [
                {at: [seen(u) for u in box] for at, box in boxes.items()},
                [spacing[k] for k in spacing],
                titles,
                self.rest,
            ]
        )

    def _dressed(self, unit: Unit, edit: Edit) -> str:
        own = json.loads(unit.own or "{}")
        for key, value in self._setting(edit, unit).items():
            own.pop(key, None)
            if value is not None:
                own[key] = value
        return json.dumps(own, sort_keys=True)

    def _setting(self, edit: Edit, unit: Unit) -> Json:
        """Which field of the look gets which value. None takes the setting away."""
        if edit.what == "font":
            old = self.style(unit, "weightedFontFamily") or {}
            return {
                "weightedFontFamily": {"fontFamily": edit.after, "weight": old.get("weight", 400)}
            }
        if edit.what == "body text size":
            return {"fontSize": {"magnitude": number(edit.after), "unit": "PT"}}
        key = "backgroundColor" if edit.what == "highlight color" else "foregroundColor"
        return {key: self._color(edit.after) if edit.after else None}

    @staticmethod
    def _color(color: str) -> Json:
        return {"color": rgb(color)}

    def holds(self, edits: Iterable[Edit]) -> bool:
        """Is each ``before`` where the edit says it is?"""
        for e in edits:
            box = self.boxes.get(e.at, [])
            if e.what == "text":
                if "".join(u.char for u in box[e.start : e.end]) != e.before:
                    return False
            elif e.what == "tab name":
                if self.titles.get(e.at) != e.before:
                    return False
            elif e.what == "line spacing":
                key = f"{e.at} {e.start}"
                if key not in self.spacing or self._spacing(key) != e.before:
                    return False
            elif e.what == "heading without text":
                if self.spacing.get(f"{e.at} {e.start}", {}).get("namedStyleType") != e.before:
                    return False
            else:
                p = next((p for p in self.paragraphs if p.at == e.at
                          and p.index[0] <= e.start <= p.index[-1]), None)  # fmt: skip
                if p is None or self.values(p, e.start).get(e.what) != e.before:
                    return False
        return True

    def ordered(self, edits: Iterable[Edit]) -> list[Edit]:
        """First the looks, while every position is still right. Then the texts from the
        end to the start, so that no change moves the place of the next."""
        edits = list(edits)
        texts = [e for e in edits if e.what == "text"]
        return [e for e in edits if e.what != "text"] + sorted(
            texts, key=lambda e: (e.at, e.start), reverse=True
        )


NO_POSITIONS = {"startIndex", "endIndex"}


def _without(thing: Any, keys: set[str]) -> Any:
    if isinstance(thing, dict):
        return {k: _without(v, keys) for k, v in thing.items() if k not in keys}
    if isinstance(thing, list):
        return [_without(v, keys) for v in thing]
    return thing


def _suggested(thing: Any) -> bool:
    if isinstance(thing, dict):
        return any((k.startswith("suggested") and v) or _suggested(v) for k, v in thing.items())
    return isinstance(thing, list) and any(map(_suggested, thing))


class Doc(TextModel):
    """A Google document. ``doc`` has to be read with its suggestions in the text, because
    only then are the positions those that an edit needs."""

    # Links to pictures change every half hour.
    PASSING = NO_POSITIONS | {"contentUri"}
    BLANK = "namedStyleType"

    def __init__(self, doc: Json) -> None:
        super().__init__(revision=doc.get("revisionId", ""))
        if _suggested(doc):
            self.blocked = "it has suggested changes that are still open"
        if not doc.get("tabs"):
            self.blocked = "its tabs could not be read"
        tabs = list(gdoc._tabs(doc.get("tabs", [])))
        for tab in tabs:
            props = tab.get("tabProperties", {})
            tab_id, title = props.get("tabId", ""), props.get("title", "")
            self.titles[tab_id] = title
            prefix = f"tab '{title}', " if len(tabs) > 1 else ""
            self._tab(tab_id, tab.get("documentTab", {}), prefix)
        gone = self.PASSING | {"elements", "paragraphStyle", "title", "revisionId",
                               "documentId", "suggestionsViewMode"}  # fmt: skip
        rest = _without({"tabs": doc.get("tabs", [])}, gone)
        for bullet in _found(rest, "bullet"):
            bullet.pop("textStyle", None)  # it follows the text of its paragraph
        self.rest = rest

    def _tab(self, tab_id: str, tab: Json, prefix: str) -> None:
        self._named = {
            s["namedStyleType"]: s
            for s in tab.get("namedStyles", {}).get("styles", [])
            if "namedStyleType" in s
        }
        self._context: dict[str, int] = {}
        self._here = f"?tab={tab_id}" if tab_id else ""  # and the last heading, further down
        self._content(tab.get("body", {}).get("content", []), f"{tab_id}|", prefix + "paragraph")
        for part in ("headers", "footers", "footnotes"):
            for n, (segment, section) in enumerate(tab.get(part, {}).items(), 1):
                label = f"{prefix}{part[:-1]} {n}, paragraph"
                self._content(section.get("content", []), f"{tab_id}|{segment}", label)

    def _content(self, content: list[Json], at: str, label: str, generated: bool = False
                 ) -> None:  # fmt: skip
        number = tables = 0
        for element in content:
            if "paragraph" in element:
                number += 1
                self._paragraph(element["paragraph"], at, f"{label} {number}", generated)
            tables += "table" in element
            for r, row in enumerate(element.get("table", {}).get("tableRows", []), 1):
                for c, cell in enumerate(row.get("tableCells", []), 1):
                    inside = label.removesuffix("paragraph")
                    table = f"{inside}table {tables}, row {r}, column {c}, paragraph"
                    self._content(cell.get("content", []), at, table, generated)
            if "tableOfContents" in element:
                inner = element["tableOfContents"].get("content", [])
                self._content(inner, at, "contents paragraph", True)  # it follows from the headings

    def _paragraph(self, paragraph: Json, at: str, where: str, generated: bool) -> None:
        style = paragraph.get("paragraphStyle", {})
        kind = style.get("namedStyleType", "NORMAL_TEXT")
        if kind not in self._context:
            self._context[kind] = len(self.contexts)
            names = dict.fromkeys((kind, "NORMAL_TEXT"))
            self.contexts.append([self._named.get(n, {}).get("textStyle", {}) for n in names])
        if style.get("headingId") and not generated and at.endswith("|"):
            self._here = f"{self._here.partition('#')[0]}#heading={style['headingId']}"
        p = Paragraph(at, where, "", [], [], kind == "NORMAL_TEXT", anchor=self._here)
        first = None
        for e in paragraph.get("elements", []):
            start, end = e.get("startIndex", 0), e.get("endIndex", 0)
            first = start if first is None else first
            if "textRun" not in e:
                self.put_other(at, start, end, _without(e, self.PASSING))
                continue
            text, own = e["textRun"].get("content", ""), e["textRun"].get("textStyle", {})
            self.put(at, start, end, text, own, self._context[kind])
            _add_run(p, start, text)
        if first is not None:
            parents = [self._named.get(n, {}).get("paragraphStyle", {})
                       for n in ("NORMAL_TEXT", kind)]  # fmt: skip
            spacing = parents[0] | parents[1] | style
            if spacing.get("lineSpacing"):
                spacing["lineSpacing"] = _plain(spacing["lineSpacing"])
            if not p.text.strip():
                # Google may set the rest anew when such a line gets another style.
                spacing = {"namedStyleType": kind}
            self.spacing[f"{at} {p.index[0] if p.index else first}"] = spacing
            odd = "" if generated else gdoc.heading_without_text(paragraph)
            if odd:
                last = paragraph["elements"][-1].get("endIndex", first + 1)
                spaces = bool(p.text.strip("\n")) and odd != "typed line"
                self.blanks.append((at, first, last, where, odd, kind, spaces,
                                    self._here))  # fmt: skip
        if p.text.strip() and not generated:
            self.paragraphs.append(p)

    def requests(self, edits: Iterable[Edit]) -> list[Json]:
        result: list[Json] = []
        for e in self.ordered(edits):
            tab, _, segment = e.at.partition("|")
            place: Json = {"tabId": tab} if tab else {}
            if segment:
                place["segmentId"] = segment
            span = place | {"startIndex": e.start, "endIndex": e.end}
            if e.what == "text":
                if e.after:  # behind the old text, so that it takes over its look
                    where = place | {"index": e.end}
                    result.append({"insertText": {"location": where, "text": e.after}})
                result.append({"deleteContentRange": {"range": span}})
            elif e.what == "tab name":
                props = {"tabId": e.at, "title": e.after}
                result.append(
                    {"updateDocumentTabProperties": {"tabProperties": props, "fields": "title"}}
                )
            elif e.what == "line spacing":
                style = {"lineSpacing": _plain(number(e.after) * 100)}
                result.append({"updateParagraphStyle": {
                    "range": span, "paragraphStyle": style, "fields": "lineSpacing"}})  # fmt: skip
            elif e.what == "heading without text":
                result.append({"updateParagraphStyle": {
                    "range": span, "paragraphStyle": {"namedStyleType": e.after},
                    "fields": "namedStyleType"}})  # fmt: skip
            else:
                setting = self._setting(e, self.boxes[e.at][e.start])
                result.append({"updateTextStyle": {
                    "range": span, "fields": ",".join(setting),
                    "textStyle": {k: v for k, v in setting.items() if v is not None}}}
                )  # fmt: skip
        return result


def _found(thing: Any, key: str) -> Iterator[Json]:
    if isinstance(thing, dict):
        for k, v in thing.items():
            if k == key and isinstance(v, dict):
                yield v
            yield from _found(v, key)
    elif isinstance(thing, list):
        for v in thing:
            yield from _found(v, key)


def _add_run(p: Paragraph, start: int, text: str) -> None:
    """The text of a paragraph without its line end, and where each character stands."""
    at = start
    first = last = None
    for char in text:
        if char != "\n":
            p.text += char
            p.index.append(at)
            first, last = at if first is None else first, at + units(char)
        at += units(char)
    if first is not None and last is not None and text.strip():
        p.runs.append((first, last))


class Deck(TextModel):
    """A Google Slides presentation."""

    FIELDS = f"revisionId,{gslides.FIELDS}"
    PASSING = NO_POSITIONS | {"contentUrl"}

    def __init__(self, deck: Json) -> None:
        super().__init__(revision=deck.get("revisionId", ""))
        self._reader = gslides._Deck(deck, None)  # type: ignore[arg-type]
        self.markers: list[Any] = []
        for number, slide in enumerate(deck.get("slides", []), 1):
            where = f"slide {number}"
            self._here = f"#slide=id.{slide.get('objectId', '')}"
            for n, element in enumerate(gslides._elements(slide.get("pageElements", [])), 1):
                self._element(element, f"{where}, box {n}")
            page = slide.get("slideProperties", {}).get("notesPage", {})
            notes = page.get("notesProperties", {}).get("speakerNotesObjectId")
            for element in page.get("pageElements", []):
                if notes and element.get("objectId") == notes:
                    text = element.get("shape", {}).get("text", {})
                    self._text(text, {}, notes, f"{where}, speaker notes", look=False)
        # Google turns the fitting of text off when a text changes, which `fixed` allows
        # only where it is off already.
        gone = self.PASSING | {"textElements", "autofit", "revisionId"}
        self.rest = [_without({k: deck.get(k) for k in ("slides", "layouts", "masters")}, gone),
                     self.markers]  # fmt: skip

    def _element(self, element: Json, where: str) -> None:
        fid = element.get("objectId", "")
        if "shape" in element:
            shape = element["shape"]
            fit = shape.get("shapeProperties", {}).get("autofit", {}).get("autofitType", "NONE")
            fits = fit in ("NONE", "AUTOFIT_TYPE_UNSPECIFIED")
            fixed = "" if fits else "its box fits the text to its size, which a change would end"
            self._text(shape.get("text", {}), shape, fid, where, fixed=fixed)
        for r, row in enumerate(element.get("table", {}).get("tableRows", [])):
            for c, cell in enumerate(row.get("tableCells", [])):
                self._text(
                    cell.get("text", {}),
                    {},
                    f"{fid}|{r}|{c}",
                    f"{where}, row {r + 1}, column {c + 1}",
                )
        art = element.get("wordArt", {}).get("renderedText", "")
        if art.strip():
            self.paragraphs.append(
                Paragraph(fid, f"{where}, word art", art, [], [], False, False,
                          "word art cannot be changed by a program", self._here)
            )  # fmt: skip

    def _text(self, text: Json, shape: Json, at: str, where: str, *, look: bool = True,
              fixed: str = "") -> None:  # fmt: skip
        p: Paragraph | None = None
        context = number = 0
        for e in text.get("textElements", []):
            start, end = e.get("startIndex", 0), e.get("endIndex", 0)
            if "paragraphMarker" in e:
                marker = _without(e["paragraphMarker"], self.PASSING)
                level = marker.get("bullet", {}).get("nestingLevel", 0)
                marker.get("bullet", {}).pop("bulletStyle", None)
                self.markers.append(marker)
                context = len(self.contexts)
                self.contexts.append(list(self._reader._inherited(shape, level)))
                number += 1
                p = Paragraph(at, f"{where}, paragraph {number}", "", [], [], False, look, fixed,
                              self._here)  # fmt: skip
                self.paragraphs.append(p)
            elif "textRun" in e and p is not None:
                run = e["textRun"]
                self.put(at, start, end, run.get("content", ""), run.get("style", {}), context)
                _add_run(p, start, run.get("content", ""))
            else:
                self.put_other(at, start, end, _without(e, self.PASSING))
        self.paragraphs = [p for p in self.paragraphs if p.text.strip()]

    def _page(self, p: Paragraph) -> str:
        return p.anchor

    @staticmethod
    def _color(color: str) -> Json:
        return {"opaqueColor": rgb(color)}

    def requests(self, edits: Iterable[Edit]) -> list[Json]:
        result: list[Json] = []
        for e in self.ordered(edits):
            fid, *cell = e.at.split("|")
            place: Json = {"objectId": fid}
            if cell:
                place["cellLocation"] = {"rowIndex": int(cell[0]), "columnIndex": int(cell[1])}
            if e.what == "text":
                size = units(e.after)
                if e.after:  # it joins the piece of text that starts or goes on here
                    result.append({"insertText": place | {"insertionIndex": e.start,
                                                          "text": e.after}})  # fmt: skip
                span = {"type": "FIXED_RANGE", "startIndex": e.start + size,
                        "endIndex": e.end + size}  # fmt: skip
                result.append({"deleteText": place | {"textRange": span}})
                continue
            setting = self._setting(e, self.boxes[e.at][e.start])
            span = {"type": "FIXED_RANGE", "startIndex": e.start, "endIndex": e.end}
            result.append({"updateTextStyle": place | {
                "textRange": span, "fields": ",".join(setting),
                "style": {k: v for k, v in setting.items() if v is not None}}})  # fmt: skip
        return result
