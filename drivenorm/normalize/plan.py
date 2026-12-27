"""From findings to proposals. A finding becomes a change only if there is one safe answer
to "what instead?" and the exact places are known. Everything else is listed as work for a
person, with the reason."""

from __future__ import annotations

import hashlib
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from dataclasses import dataclass, field, replace

from googleapiclient.errors import HttpError

from drivenorm.baseline import Baseline
from drivenorm.compare import LEARNED, NOTE, RULE, UNUSUAL_FONT, Finding
from drivenorm.drive import FOLDER, GOOGLE_SHEET, Drive, Json, OutOfScope
from drivenorm.facts import OUTSIDE
from drivenorm.features import COLOR, NAME_CHECKS, PRESENCE
from drivenorm.normalize import office
from drivenorm.normalize.google import comments, details, load, namesakes, why_not
from drivenorm.normalize.models import LISTED, Spot, TextModel, clipped, digest, telling
from drivenorm.normalize.proposal import (
    CONVERT,
    LOOK,
    MANUAL,
    MOVE,
    RENAME,
    TEXT,
    Item,
    Proposal,
)
from drivenorm.normalize.review import exact
from drivenorm.normalize.words import TEXT_CHECKS, name_facts, new_name
from drivenorm.readers.local import Unreadable
from drivenorm.rules import ID, matches
from drivenorm.store import FileStatus
from drivenorm.text import HIDDEN


def _why(f: Finding) -> str:
    """The evidence, with what the rule says if there is one."""
    if f.basis != RULE:
        return f.evidence
    return f.evidence.replace("Your rule", f"Your rule: {f.advice}", 1)


_HEX = "#[0-9a-f]{6}"
# What a program can set, and what a value has to look like. "" means "none at all".
SETTABLE = {
    "font": r"[^\s#].*",
    "font of empty cells": r"[^\s#].*",
    "body text size": r"\d+(\.\d+)? pt",
    "text size": r"\d+(\.\d+)? pt",
    "line spacing": r"\d+(\.\d+)?",
    "row height": r"\d+ px( or \d+ px)*",
    "text color": f"({_HEX})?",
    "highlight color": f"({_HEX})?",
    "cell color": f"({_HEX})?",
    "link color": f"({_HEX})?",
    "tab name": r"\S.*",
    "several tab names": r"\S.*",
    "heading without text": "",
    "yes/no text": "",
    "unused grid": "",
    "narrow column": "",
    "import note": "",
    "dash": r".+",
    "quotes": r".+",
    "arrow": r".+",
    "box symbol": r".+",
    "hidden character": "",
}
WHY_BY_HAND = {
    "placeholder": "only you know what belongs here",
    "error cell": "a formula has to be corrected, and only you know what it should give",
    "long heading": "whether this is a heading or body text is for you to say",
    "conditional formatting color": "the color is part of a rule with a meaning. Keep the rule, "
    "and choose the color in it by hand",
    "bullet": "Google only offers fixed sets of bullets, and setting one rebuilds the list",
    "bullet color": "Google changes it only together with the text of its line",
    "typed bullet": "a program can't tell a list from a sentence that starts like one",
    "link without underline": "select the link and press Ctrl+U or Cmd+U",
    "separator": "Google lets no program insert a horizontal line. Use Insert > Horizontal line, "
    "then delete this",
    "unresolved color": "it belongs to the file's theme, or nobody set it. Choose a color of "
    "Google's picker, or change the theme",
    "import comment": "only its author can change a comment, and its replies would go with it",
    "duplicate name": "only you know which of the files is needed",
    "box symbol": "it may stand for a task",
    "file format": "",
}
UNSEEN = frozenset({*COLOR, "link color", "unresolved color", "separator", "bullet"})
NOTES = {
    "unused grid": "Pictures that float over the cells can't be seen by a program, nor can "
    "spreadsheets that read this one. Look first",
    "yes/no text": "The cells keep what they hold, so formulas see the same as before. Only the "
    "rows from the first to the last answer get a checkbox",
    "narrow column": "The width is estimated, because Google does not tell how wide a text is",
}
MOST_SHOWN = 5000  # characters: nobody can approve what they do not see
SHARED = "Shared with others, who will see the change"


@dataclass
class Plan:
    items: list[Item] = field(default_factory=list)
    skipped: int = 0  # rejected before, and nothing has changed since
    unread: dict[str, str] = field(default_factory=dict)  # file ID: its path, and why


class Planner:
    """``rejected`` holds the IDs of what the person turned down before."""

    def __init__(self, drive: Drive, baseline: Baseline, rejected: Set[str] = frozenset()) -> None:
        self.drive, self.baseline, self.rejected = drive, baseline, rejected
        self._paths: dict[str, list[str]] | None = None

    def plan(self, files: Sequence[FileStatus], findings: Iterable[Finding], batch: int = 1
             ) -> Plan:  # fmt: skip
        by_file: defaultdict[str, list[Finding]] = defaultdict(list)
        for f in findings:
            if f.basis != NOTE or f.feature == "duplicate name":
                by_file[f.file_id].append(f)
        result = Plan()
        todo = [f for f in files if f.file_id in by_file]
        # Files with a font you hardly have come before those with one that is all over.
        todo.sort(key=lambda s: not any(UNUSUAL_FONT in f.evidence for f in by_file[s.file_id]))
        for number, status in enumerate(todo, 1):
            try:
                proposals = list(self.for_file(status, by_file[status.file_id]))
            except OutOfScope:
                continue  # it went away while it was read
            except (HttpError, Unreadable, ValueError, LookupError, TypeError, AttributeError
                    ) as error:  # fmt: skip
                why = f"Google answered {error.resp.status}" if isinstance(error, HttpError) else (
                    str(error) or type(error).__name__)  # fmt: skip
                result.unread[status.file_id] = f"{status.path}: {why}"
                continue
            for p in proposals:
                if p.rejection in self.rejected:
                    result.skipped += 1
                else:
                    result.items.append(Item(p, batch, edits=p.edits, state=p.state))
            if number % 25 == 0:
                print(f"  planned {number:,} of {len(todo):,}", file=sys.stderr, flush=True)
        _one_target(result.items)
        return result

    def for_file(self, status: FileStatus, findings: Sequence[Finding]) -> Iterator[Proposal]:
        meta = details(self.drive, status.file_id)
        if meta is None or self.drive.why_outside(meta):
            return  # it went away since the scan
        make = _Maker(status, meta, self)
        names = [f for f in findings if f.feature in NAME_CHECKS]
        content, google = [], meta["mimeType"] not in office.TARGETS
        for f in findings:
            if f.feature == "location":
                yield self._move(make, f)
            elif f.feature == "file format" or f in names:
                continue
            elif f.feature in SETTABLE or (f.feature in LISTED and google):
                content.append(f)
            else:
                yield make.by_hand(f, WHY_BY_HAND.get(f.feature, "this has no safe automatic fix"))
        if names:
            yield from self._rename(make, names)
        convert = next((f for f in findings if f.feature == "file format"), None)
        if meta["mimeType"] in office.TARGETS:
            yield from self._office(make, convert, content)
        elif content:
            yield from self._content(make, content)

    def still_follows(self, status: FileStatus, findings: Sequence[Finding], p: Proposal) -> bool:
        """Do these findings still give this proposal, with the same rule or habit behind it?"""
        because = [f for f in findings if f.finding_id == p.finding_id]
        if p.operation == RENAME:  # one name for several findings
            said = {f: f"{f.feature}: {f.value}" for f in findings
                    if f.basis == p.basis and f.feature in NAME_CHECKS}  # fmt: skip
            because = [f for f, words in said.items() if words in p.value]
            if ", ".join(sorted(said[f] for f in because)) != p.value:
                return False
        policies = [_Maker(status, {}, self)._policy(f) for f in because]
        whole = p.operation in (RENAME, MOVE, CONVERT)
        return bool(policies) and p.policy == (digest(policies)[:12] if whole else policies[0])

    # -- content ------------------------------------------------------------------------

    def _look(self, fid: str) -> Callable[[], None]:
        """For right before each request that reads a file, and before each new attempt: is it
        still in the person's own My Drive? If not, ``OutOfScope`` ends the reading."""

        def look() -> None:
            self.drive.still_mine(fid)

        return look

    def _content(self, make: _Maker, findings: list[Finding]) -> Iterator[Proposal]:
        why = why_not(self.drive, make.meta, "canEdit")
        if why:
            yield from (make.by_hand(f, why) for f in findings)
            return
        look = self._look(make.meta["id"])
        model = load(self.drive, make.meta, look)
        state = model.fingerprint
        notes = [] if model.blocked or not isinstance(model, TextModel) else list(
            comments(self.drive, make.meta["id"], before=look).values())  # fmt: skip
        for f in findings:
            wanted, why = ("", "") if f.feature in LISTED else one_answer(f)
            if why:
                yield make.by_hand(f, why)
                continue
            spots = model.spots(f.feature, f.value, wanted)
            if not spots:
                yield make.by_hand(f, "the exact place could not be found")
            for spot, content in zip(spots, telling(spots), strict=True):
                yield make.content(f, wanted, _commented(spot, notes), state, content)

    def _office(self, make: _Maker, convert: Finding | None, findings: list[Finding]
                ) -> Iterator[Proposal]:  # fmt: skip
        """An Office file is changed by converting it. Its other changes go with that."""
        first = "an Office file is not changed itself. Convert it to a Google file first"
        if convert is None:
            yield from (make.by_hand(f, first) for f in findings)
            return
        meta = make.meta
        _, why, facts = self.convertible(meta)
        found = meta.get("md5Checksum", "")
        if why or facts is None:
            yield make.by_hand(convert, why)
            yield from (make.by_hand(f, first) for f in findings)
            return
        target = office.TARGETS[meta["mimeType"]]
        # Only a look that is compared after the conversion can be changed along with it.
        later = [f for f in findings if f.feature not in {*TEXT_CHECKS, *office.LOOKS}]
        note = office.ALWAYS_LOST
        if later:
            said = ", ".join(sorted({f.feature for f in later}))
            note += f" Review the new file again for: {said}."
        yield make.whole([convert], CONVERT, meta["name"], google_name(meta["name"]), found,
                         wanted=target, note=note)  # fmt: skip
        for f in findings:
            if f in later:
                continue
            wanted, why = one_answer(f)
            if why:
                yield make.by_hand(f, why)
                continue
            spots = office.spots(facts, f.feature, f.value, wanted)
            for spot, content in zip(spots, telling(spots), strict=True):
                yield make.content(f, wanted, spot, found, content, converting=True)

    def convertible(
        self, meta: Json, drive: Drive | None = None, look: Callable[[], None] | None = None
    ) -> tuple[bytes, str, office.Texts | None]:
        """(contents, why not, what was read) of an Office file. ``look`` is done right before
        each request that reads it."""
        look = look or self._look(meta["id"])
        drive = drive or self.drive
        why = why_not(drive, meta, "canTrash")
        if not why and meta.get("shared"):
            why = "it is shared, and the Google file would not be shared with the same people"
        if not why and comments(drive, meta["id"], resolved=True, before=look):
            why = "it has comments, open or resolved, which would be lost"
        if why:
            return b"", why, None
        data = drive.execute(drive.drive.files().get_media(fileId=meta["id"]), before=look)
        facts = office.read(meta, data, self.drive.max_rows)
        lost = office.risks(facts, data) or office.unreadable(facts, data)
        if lost:
            why = f"a conversion could lose or change this: {', '.join(lost)}"
        if hashlib.md5(data, usedforsecurity=False).hexdigest() != meta.get("md5Checksum"):
            why = "what Google sent is not the whole file"
        return data, why, facts

    # -- the file itself ----------------------------------------------------------------

    def _rename(self, make: _Maker, findings: list[Finding]) -> Iterator[Proposal]:
        """One new name for everything your rules ask. What is only unusual is proposed on
        its own: it must not come along with an approval of something else."""
        why, name = why_not(self.drive, make.meta, "canRename"), make.meta["name"]
        google = make.meta["mimeType"] not in office.TARGETS
        ruled = ""
        for basis in (RULE, LEARNED):
            mine = [f for f in findings if f.basis == basis]
            if ruled:  # what the new name by your rules puts right too is not asked twice
                left = name_facts(ruled, google)
                mine = [f for f in mine if (f.feature, f.value) in left]
            fixes = {}
            for f in mine:
                wanted, unclear = one_answer(f, any_value=True)
                if not unclear:
                    fixes[f.feature, f.value] = (f.feature, f.value, wanted)
            new, done = new_name(name, fixes.values(), google)
            taken = why
            if not why and new != name:
                for folder in make.meta.get("parents", []):
                    if namesakes(self.drive, folder, new):
                        taken = f"another file in this folder is already called '{new}'"
            for f in mine:
                if (f.feature, f.value) not in done or taken:
                    unclear = one_answer(f, any_value=True)[1]
                    yield make.by_hand(f, taken or unclear or "the new name needs your judgement")
            if done and new != name and not taken:
                chosen = [f for f in mine if (f.feature, f.value) in done]
                fixed = ", ".join(sorted(f"{f.feature}: {f.value}" for f in chosen))
                said = "; ".join(f"{f.feature}: {_why(f)}" for f in chosen)
                yield make.whole(chosen, RENAME, name, new, name, wanted=new, value=fixed,
                                 why=said)  # fmt: skip
                ruled = new if basis == RULE else ruled

    def _move(self, make: _Maker, f: Finding) -> Proposal:
        why = why_not(self.drive, make.meta, "canMoveItemWithinDrive")
        here = make.meta.get("parents", [])
        if why or not f.wanted:
            return make.by_hand(f, why or "which folder it belongs in is for you to say")
        if len(f.wanted) > 1:
            return make.by_hand(f, f"your rules allow several folders: {' or '.join(f.wanted)}")
        ids = self.folders(f.wanted[0], learned=f.basis == LEARNED)
        if len(ids) != 1 or len(here) != 1:
            return make.by_hand(f, "there is no folder of that name yet" if not ids else
                                "more than one folder has that name")  # fmt: skip
        old, new = details(self.drive, here[0]), details(self.drive, ids[0])
        why = moving_changes_access(old, new) or self.drive.why_outside(new or {})
        if why or old is None or new is None:
            return make.by_hand(f, why)
        path = self._path(new)
        return make.whole([f], MOVE, f.folder or "(top of the Drive)", path or "(top of the Drive)",
                          here[0], wanted=ids[0])  # fmt: skip

    def folders(self, wanted: str, learned: bool) -> list[str]:
        """The IDs of the folders that a rule or the baseline means."""
        if learned:
            return [wanted]
        if wanted.startswith(ID):
            return [wanted.removeprefix(ID)]
        if self._paths is None:
            self._paths = {}
            for fid, meta in list(self.drive.known.items()):
                if meta.get("mimeType") == FOLDER and not meta.get("trashed"):
                    self._paths.setdefault(self._path(meta), []).append(fid)
        return [i for path, ids in self._paths.items() if matches(path, wanted) for i in ids]

    def _path(self, meta: Json, drive: Drive | None = None) -> str:
        drive = drive or self.drive
        if not meta.get("parents"):
            return "" if meta["id"] == drive.root else f"{OUTSIDE}/{meta['name']}"
        return drive.place(meta)[0]

    def said_path(self, meta: Json, drive: Drive) -> str:
        """A folder as a proposal shows it, looked up with this sign-in."""
        return self._path(meta, drive) or "(top of the Drive)"


def google_name(name: str) -> str:
    return re.sub(r"\.(docx|xlsx|pptx)$", "", name, flags=re.I)


def moving_changes_access(old: Json | None, new: Json | None) -> str:
    """A file takes over who may open it from its folder. So it is only moved between
    folders that nobody else can open."""
    if old is None or new is None or new.get("trashed") or new.get("mimeType") != FOLDER:
        return "the folder cannot be opened"
    if not new.get("ownedByMe", False) or old.get("shared") or new.get("shared"):
        return "one of the two folders is shared, so a move would change who can open the file"
    return ""


def one_answer(f: Finding, any_value: bool = False) -> tuple[str, str]:
    """(what it should be, why that is not known)"""
    if f.wanted is None and f.feature not in PRESENCE:  # to forbid those is to want none
        return "", "your rule says what not to use, but not what to use instead"
    if f.wanted and f.feature == "row height":  # each tab shows which one is its own
        return " or ".join(f.wanted), ""
    if f.wanted and len(f.wanted) > 1:
        return "", f"your rules allow more than one: {', '.join(f.wanted)}"
    wanted = f.wanted[0] if f.wanted else ""
    if f.feature in PRESENCE and f.feature != "box symbol":
        wanted = ""
    if f.feature == "link color" and wanted == "no color set":
        wanted = ""
    if any_value:
        return wanted, ""
    if not re.fullmatch(SETTABLE[f.feature], wanted):
        return "", WHY_BY_HAND.get(
            f.feature
        ) or f"'{wanted or 'none'}' can stand for several things"
    return wanted, ""


def _commented(spot: Spot, notes: Sequence[str]) -> Spot:
    """A comment is lost when all the text it is about is replaced."""
    gone = [e.before for e in spot.edits if e.what == "text"]
    if any(note and note in text for note in notes for text in gone):
        return replace(spot, then="", edits=(), reason="a comment is about exactly this text")
    return spot


def _one_target(items: list[Item]) -> None:
    """Two files that would get the same name in the same folder are for a person."""
    targets = Counter((i.proposal.folder, i.proposal.then) for i in items
                      if i.proposal.operation == RENAME)  # fmt: skip
    for n, i in enumerate(items):
        p = i.proposal
        if p.operation == RENAME and targets[p.folder, p.then] > 1:
            why = f"several files in this folder would be called '{p.then}'"
            items[n] = Item(_manual(p, why), i.batch, state=p.state)


def _manual(p: Proposal, why: str) -> Proposal:
    return replace(p, operation=MANUAL, edits=(), then="", note=why)


class _Maker:
    """Fills in what all proposals of one file have in common."""

    def __init__(self, status: FileStatus, meta: Json, planner: Planner) -> None:
        self.status, self.meta, self.rules = status, meta, planner.baseline.rules

    def _policy(self, f: Finding) -> str:
        """The rules or the habit behind a finding. Another one may lead to another answer."""
        s = self.status
        if f.feature == "location":
            said = [repr(p) for p in self.rules.places if matches(s.name, p.name)]
        elif f.basis == RULE and s.facts:
            rules = self.rules.find(s.facts.kind, s.path, f.feature, s.ids)
            said = [repr(r) for r in rules]
        else:
            said = []
        return digest([f.basis, said, list(f.wanted or ())])[:12]

    def _make(self, f: Finding, operation: str, **more: object) -> Proposal:
        s = self.status
        data: dict[str, object] = {
            "file_id": s.file_id, "name": self.meta["name"], "folder": f.folder, "url": s.url,
            "format": s.format, "check": f.feature, "operation": operation, "value": f.value,
            "wanted": "", "where": f.where, "now": f.snippet or f.found, "then": "", "count": 1,
            "why": _why(f), "basis": f.basis, "policy": self._policy(f), "state": "",
            "content": digest([f.value, f.snippet]), "finding_id": f.finding_id,
            "home": next(iter(self.meta.get("parents", [])), ""),
        }  # fmt: skip
        return Proposal(**(data | more))  # type: ignore[arg-type]

    def by_hand(self, f: Finding, why: str) -> Proposal:
        now = f.snippet or f.found
        if f.feature in UNSEEN and f.snippet:  # the text alone does not show what is wrong
            now = f"{f.value} (“{f.snippet}”)"
        return self._make(f, MANUAL, note=why, wanted=" or ".join(f.wanted or ()), now=now,
                          content=digest([f.value, f.found, f.where, f.snippet, self._others(f)])
                          )  # fmt: skip

    def _others(self, f: Finding) -> list[str]:
        """A finding names only its first place. A rejection is about all of them."""
        office_file = self.meta["mimeType"] in office.TARGETS and f.feature in WHY_BY_HAND
        return [self.meta.get("md5Checksum", "")] if office_file else []

    def content(self, f: Finding, wanted: str, spot: Spot, state: str, content: str, *,
                converting: bool = False) -> Proposal:  # fmt: skip
        said = {"wanted": wanted, "where": spot.where, "now": spot.now, "count": spot.count,
                "state": state, "content": content, "anchor": spot.anchor}  # fmt: skip
        if f.feature == "hidden character":  # or the text would look the same as before
            char = next(c for c, label in HIDDEN.items() if label == f.value)
            said["now"] = spot.now.replace(char, f"[{f.value}]")
        reason = WHY_BY_HAND[f.feature] if f.feature in LISTED else spot.reason
        if max(len(exact(str(said["now"]))), len(exact(spot.then))) > MOST_SHOWN:
            reason, said["now"] = "the text is too long to show it all here", clipped(spot.now, 0)
        if reason:
            return self._make(f, MANUAL, note=reason, **said)
        notes = [SHARED] if self.meta.get("shared") else []
        if converting:
            notes.append("Done in the converted file, so only if you approve the conversion too")
        if f.feature in TEXT_CHECKS and self.meta["mimeType"] == GOOGLE_SHEET:
            notes.append("Not checked: filters, color rules and other spreadsheets that look for "
                         "this text")  # fmt: skip
        if f.feature in ("tab name", "several tab names"):
            notes.append("Links to this tab keep working")
        notes += [NOTES[f.feature]] if f.feature in NOTES else []
        return self._make(
            f, TEXT if f.feature in TEXT_CHECKS else LOOK, then=spot.then or "(none)",
            edits=spot.edits, note=". ".join(notes), with_conversion=converting, **said,
        )  # fmt: skip

    def whole(self, because: Sequence[Finding], operation: str, now: str, then: str, state: str,
              *, wanted: str, value: str = "", why: str = "", note: str = ""
              ) -> Proposal:  # fmt: skip
        """A change of the file as such: its name, its place or its format."""
        if not note and self.meta.get("shared"):
            note = SHARED
        f = because[0]
        return self._make(f, operation, where="", now=now, then=then, state=state, wanted=wanted,
                          value=value or f.value, content=digest([state, now]),
                          policy=digest([self._policy(b) for b in because])[:12],
                          why=why or _why(f), note=note)  # fmt: skip
