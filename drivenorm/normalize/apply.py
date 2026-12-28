"""Carry out what was approved, and nothing else.

For each file: look whether it is still as it was when the change was proposed, work out
what it has to be afterwards, note that, write, read the file again and compare. The note
comes before the writing. So after a crash or a lost answer the next run can tell from the
file itself whether the change was made, and does not make it twice.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from googleapiclient.errors import HttpError

from drivenorm.drive import (
    SERVER_ERRORS,
    STAGED,
    ConnectionLost,
    Drive,
    DriveError,
    Json,
    StorageFull,
)
from drivenorm.normalize import google, office
from drivenorm.normalize.book import Book
from drivenorm.normalize.google import Model
from drivenorm.normalize.ledger import Conversion, Ledger, Review
from drivenorm.normalize.models import clashes, digest, shifted, telling
from drivenorm.normalize.plan import Planner, google_name, moving_changes_access
from drivenorm.normalize.proposal import (
    APPROVED,
    BY_HAND,
    CONFLICT,
    CONVERT,
    DONE,
    FAILED,
    LATER,
    LOOK,
    MOVE,
    PENDING,
    REJECTED,
    RENAME,
    REPLACED,
    SENT,
    STALE,
    TEXT,
    TURNED_DOWN,
    UNSURE,
    VERIFIED,
    Item,
)
from drivenorm.normalize.review import Answers
from drivenorm.readers.local import Unreadable

ATTEMPTS = 3
SIZES = ("row height", "narrow column")
HISTORY = "To go back, open the file in Google and choose File > Version history"
CHANGED = "the file has changed since this was proposed"
MOVED = "the file is in another folder since this was proposed"
UNSUPPORTED = (
    "it rested on files or rules that have changed, moved or left your own My Drive since, and it "
    "does not follow any more"
)
NOT_KNOWN = "the file could not be read, so it is not known whether this still follows"
DEPENDS = ""  # on whether something had been sent before


def _seal(model: Model) -> str:
    """Stands for all that is in a file, and for what its formulas give."""
    results = f" {model.results()}" if isinstance(model, Book) else ""
    return model.fingerprint + results


class Failed(Exception):
    """This file was not changed as it should be, said in plain words. ``outcome`` is what
    becomes of its changes. FAILED and STALE say that nothing was changed. When that is not
    certain, it is UNSURE."""

    def __init__(self, why: str, outcome: str = FAILED) -> None:
        super().__init__(why)
        self.outcome = outcome


SOMEONE = (
    "someone changed the converted file '{}' before it was finished, or it could not be compared. "
    "Look at both files. Keep the one you want, without 'CONVERTING' in its name, and move the "
    "other to the trash"
)


LEFT = (
    "{}, so the unfinished converted file '{}' was left where it is. Move it to the trash yourself"
)


@dataclass
class Choice:
    """The decisions, checked, before anything is done."""

    items: list[Item]
    problems: list[str] = field(default_factory=list)
    policy: str = ""
    # Sent by an interrupted run, and no longer following from where the files are now. If it
    # turns out that they never arrived, they are not sent again. What becomes of them, and why.
    unsupported: Mapping[str, tuple[str, str]] = field(default_factory=dict)

    @property
    def code(self) -> str:
        """Stands for exactly these decisions. apply only takes the code of the last
        preview, so nothing is done that was not shown."""
        said = [self.policy, sorted((i.id, i.decision) for i in self.items)]
        return digest([*said, sorted(self.unsupported)] if self.unsupported else said)[:8]

    @property
    def approved(self) -> list[Item]:
        return [i for i in self.items if i.decision == APPROVED and not i.resolved]

    def waiting(self) -> list[Item]:
        """Approved changes in an Office file whose conversion was not approved."""
        converting = {i.proposal.file_id for i in self.approved if i.proposal.operation == CONVERT}
        return [i for i in self.approved
                if i.proposal.with_conversion and i.proposal.file_id not in converting]  # fmt: skip


def choose(review: Review, items: Sequence[Item], answers: Answers) -> Choice:
    """What each change has as its decision now. What is finished stays as it is, and what
    was sent to Google and not checked yet has to be looked after first."""
    choice = Choice([], list(answers.problems), review.policy)
    for item in items:
        told = answers.decisions.get(item.id, "")
        settled = item.outcome == SENT or (item.resolved and item.outcome != TURNED_DOWN)
        if settled and told != item.decision and item.outcome != REPLACED:
            choice.problems.append(
                f"{item.proposal.name}: the decision for {item.id} was changed after it was "
                f"carried out ({item.outcome}), so it is not used"
            )
        if not settled:
            back = item.outcome == TURNED_DOWN and told != REJECTED  # thought better of it
            item = replace(item, decision=told, outcome=PENDING if back else item.outcome)
        choice.items.append(item)
    return choice


class Applier:
    """``reader`` is the normal sign-in. ``writer`` is called for the other one, which may
    write, and only when there is something to write."""

    def __init__(self, reader: Drive, writer: Callable[[], Drive], ledger: Ledger, review: Review,
                 planner: Planner, follow: Callable[[str, str], None]) -> None:  # fmt: skip
        self.reader, self._writer, self.ledger = reader, writer, ledger
        self.review, self.planner = review, planner
        self._follow = follow  # what was learned from a file goes on under another ID
        self.unsupported: Mapping[str, tuple[str, str]] = {}
        self.items: dict[str, Item] = {}
        self.touched: dict[str, str] = {}  # files that were changed, and what became of them
        self.begun: set[str] = set()  # what an earlier run had sent and not checked

    @property
    def writer(self) -> Drive:
        return self._writer()

    def run(self, choice: Choice, still_there: Callable[[Item], str]) -> list[Item]:
        self.items = {i.id: i for i in choice.items}
        self.begun = {i.id for i in choice.items if i.outcome == SENT}
        self.unsupported = choice.unsupported
        for item in sorted(choice.items, key=lambda i: i.decision == REJECTED):
            self._decide(item)
        waiting = {i.id for i in choice.waiting()}
        for i in waiting:
            self._set(self.items[i], PENDING, "waits for the conversion, which is not approved")
        files: defaultdict[str, list[str]] = defaultdict(list)
        for item in choice.approved:
            if item.id not in waiting:
                files[item.proposal.file_id].append(item.id)
        for fid, ids in files.items():
            self._file(fid, ids)
        for item in list(self.items.values()):
            if item.decision == DONE and not item.resolved:
                try:
                    left = still_there(item)
                except ConnectionLost:
                    raise
                except (DriveError, Unreadable, HttpError, ValueError, LookupError) as error:
                    left = f"it could not be checked: {error}"
                self._set(item, PENDING if left else BY_HAND, left)
        return list(self.items.values())

    def _decide(self, item: Item) -> None:
        if item.outcome == SENT or (item.resolved and item.outcome != TURNED_DOWN):
            return
        if item.decision == REJECTED:
            self.ledger.reject(item.proposal)
            made = self.ledger.conversion(item.id)
            if made and made.state != "finished":
                self._guarded([item.id], lambda: self._call_off(item, made))
            else:
                self._set(item, TURNED_DOWN)
        else:
            self.ledger.allow_again(item.proposal.rejection)  # it may have been rejected before
            detail = "" if item.decision in (LATER, "") and item.outcome == PENDING else item.detail
            self._set(item, item.outcome, detail)

    def _set(self, item: Item, outcome: str, detail: str = "", **more: object) -> Item:
        new = replace(item, outcome=outcome, detail=detail, **more)  # type: ignore[arg-type]
        self.items[item.id] = new
        self.ledger.save(self.review.id, new)
        return new

    def _set_all(self, ids: Sequence[str], outcome: str, detail: str = "", **more: object) -> None:
        news = [replace(self.items[i], outcome=outcome, detail=detail, **more)  # type: ignore[arg-type]
                for i in ids]  # fmt: skip
        self.items |= {n.id: n for n in news}
        self.ledger.save(self.review.id, *news)

    # -- one file -----------------------------------------------------------------------

    def _file(self, fid: str, ids: Sequence[str]) -> None:
        """First the content, then the name and the place, and the conversion last."""
        mine = [self.items[i] for i in ids]
        content = [
            i.id
            for i in mine
            if i.proposal.operation in (TEXT, LOOK) and not i.proposal.with_conversion
        ]
        self._guarded(content, lambda: self._content(fid, content))
        for item in mine:
            if item.proposal.operation == RENAME:
                self._guarded([item.id], lambda i=item: self._rename(i))  # type: ignore[misc]
            if item.proposal.operation == MOVE:
                self._guarded([item.id], lambda i=item: self._move(i))  # type: ignore[misc]
        for item in mine:
            if item.proposal.operation == CONVERT:
                extras = [i.id for i in mine if i.proposal.with_conversion]
                self._guarded([item.id, *extras], lambda i=item, e=extras: self._convert(i, e))  # type: ignore[misc]

    def _guarded(self, ids: Sequence[str], work: Callable[[], None]) -> None:
        """A problem with one file is written down and does not keep the others waiting. A
        lost connection stops the run: what was sent stays marked until it is looked at."""
        if not ids:
            return
        try:
            work()
        except Failed as error:
            self._fail(ids, str(error), error.outcome)
        except HttpError as error:
            if error.resp.status in SERVER_ERRORS:
                raise ConnectionLost(
                    "Google has trouble at the moment. Run drivenorm preview and apply again: what "
                    "was not finished is looked at first"
                ) from error
            self._stuck(ids, f"Google answered {error.resp.status}")
        except ValueError as error:
            self._stuck(ids, str(error))
        except DriveError:
            raise
        except Exception as error:  # one odd file must not keep the others waiting for good
            self._stuck(ids, f"an unexpected problem ({type(error).__name__}: {error})")

    def _never_arrived(self, ids: Sequence[str]) -> list[str]:
        """These were sent by an earlier run and are not in the file. They are done now, unless
        what they rested on has changed since. Returns those that can be done."""
        self._set_all(ids, PENDING)
        gone = [i for i in ids if i in self.unsupported]
        for i in gone:
            self._set(self.items[i], *self.unsupported[i])
        return [i for i in ids if i not in gone]

    def _fail(self, ids: Sequence[str], why: str, outcome: str) -> None:
        for i in ids:
            item = self.items[i]
            if not item.resolved:
                sent = UNSURE if item.outcome == SENT else FAILED
                self._set(item, outcome or sent, why)

    def _stuck(self, ids: Sequence[str], why: str) -> None:
        """Something nobody foresaw. What was not sent has failed. What was sent may have
        been done, so it stays marked, and the next run looks at it first. If that run
        cannot tell either, it is for the person."""
        for i in ids:
            item = self.items[i]
            if item.resolved:
                continue
            if item.outcome != SENT:
                self._set(item, FAILED, why)
            elif i in self.begun:
                self._set(item, UNSURE, f"{why}. Look at the file yourself. {HISTORY}")
            else:
                self._set(item, SENT, f"not verified: {why}. Run drivenorm preview and apply "
                          "again to look at it")  # fmt: skip

    def _why_not(self, meta: Json | None, capability: str) -> str:
        """The folders around it are looked up anew: each can have moved since."""
        self.writer.known.clear()
        return google.why_not(self.writer, meta, capability)

    def _still(self, old: Json, capability: str) -> google.Look:
        """The last look before something is written: may it still be changed, and is it
        where it was?"""

        def look(now: Json | None) -> str:
            why = self._why_not(now, capability)
            if not why and now is not None and now.get("parents") != old.get("parents"):
                why = "the file is in another folder by now"
            return why

        return look

    def _open(self, fid: str, capability: str) -> Json:
        """The file as it is now, if it still may be changed and is where it was."""
        meta = google.details(self.writer, fid)
        why = self._why_not(meta, capability)
        if why or meta is None:
            raise Failed(why, DEPENDS)
        mine = [i.proposal for i in self.items.values() if i.proposal.file_id == fid]
        homes = {p.home for p in mine} | {
            i.proposal.wanted for i in self.items.values()
            if i.proposal.file_id == fid and i.proposal.operation == MOVE
            and i.outcome in (SENT, VERIFIED)}  # fmt: skip
        if meta.get("parents", [""])[0] not in homes:
            sent = any(i.outcome == SENT for i in self.items.values() if i.proposal in mine)
            raise Failed(MOVED, UNSURE if sent else STALE)
        return meta

    def _look(self, fid: str, sent: bool = False) -> Callable[[], None]:
        """For right before each request that reads a file, and before each new attempt.
        ``sent``: it is read to see what became of a change."""
        still_open = google.still_open(self.writer, fid)

        def look() -> None:
            try:
                still_open()
            except google.Stopped as error:
                if sent:
                    raise Failed(f"the change was sent, and what became of it could not be "
                                 f"checked: {error}. {HISTORY}", UNSURE) from error  # fmt: skip
                raise Failed(str(error), DEPENDS) from error

        return look

    def _load(self, meta: Json, sent: bool = False) -> Model:
        return google.load(self.writer, meta, self._look(meta["id"], sent))

    def _comments(self, fid: str, resolved: bool = False, sent: bool = False) -> dict[str, str]:
        return google.comments(self.writer, fid, resolved, self._look(fid, sent))

    # -- content ------------------------------------------------------------------------

    def _content(self, fid: str, ids: list[str]) -> None:
        meta = self._open(fid, "canEdit")
        model = self._load(meta)
        sent = [i for i in ids if self.items[i].outcome == SENT]
        if sent:  # by a run that did not get to look
            items = [self.items[i] for i in sent]
            if self._landed(model, items):
                results = items[0].expected.partition(" ")[2]
                if results and isinstance(model, Book) and results != model.results(
                        e for i in items for e in i.edits):  # fmt: skip
                    self._fail(sent, "the change was made, and the result of a formula is not "
                               f"what it had to be. {HISTORY}", UNSURE)  # fmt: skip
                    return
                self._settle(meta, model, sent)
            elif model.fingerprint != items[0].state:
                self._fail(sent, "the change was sent, and since then the file is neither as it "
                           f"was nor as it had to become. {HISTORY}", UNSURE)  # fmt: skip
            else:
                sent = [i for i in sent if i not in self._never_arrived(sent)]
            ids = [i for i in ids if i not in sent]
        ready, now = [], model.fingerprint
        for i in ids:
            item = self.items[i]
            if item.state != now or not model.holds(item.edits) or model.blocked:
                self._set(item, STALE, model.blocked or CHANGED)
            else:
                ready.append(i)
        bad = clashes([(i, e) for i in ready for e in self.items[i].edits])
        self._set_all(sorted(bad), CONFLICT, "it changes the same place as another approved change")
        ready = [i for i in ready if i not in bad]
        if ready:
            self._send(meta, model, ready)

    def _landed(self, model: Model, items: Sequence[Item]) -> bool:
        """Is the file what it had to become? Heights and widths are looked up by themselves."""
        heights = [e._replace(before=e.after) for i in items for e in i.edits
                   if e.what in SIZES]  # fmt: skip
        expected = items[0].expected.partition(" ")[0]
        return expected == model.fingerprint and model.holds(heights)

    def _send(self, meta: Json, model: Model, ids: Sequence[str], outcome: str = VERIFIED) -> Model:
        """Write, whatever becomes of the answer look at the file, and compare."""
        edits = [e for i in ids for e in self.items[i].edits]
        expected = model.expected(edits)
        if expected == model.fingerprint and any(e.what not in SIZES for e in edits):
            raise Failed("the change would make no difference")
        notes = {} if isinstance(model, Book) else self._comments(meta["id"])
        results = f" {model.foretold(edits)}" if isinstance(model, Book) else ""
        self._set_all(ids, SENT, expected=expected + results)
        lost = False  # an attempt that may still arrive
        for attempt in range(1, ATTEMPTS + 1):
            try:
                google.edit(self.writer, meta, model, edits, self._still(meta, "canEdit"))
            except google.Stopped as error:
                raise Failed(str(error), UNSURE if lost else STALE) from error
            except Exception as error:  # whatever it is, the file says what became of it
                refused = isinstance(error, HttpError) and error.resp.status not in SERVER_ERRORS
                if isinstance(error, DriveError) and not isinstance(error, ConnectionLost):
                    raise
                after = self._load(meta, sent=True)
                if self._landed(after, [self.items[i] for i in ids]):
                    break
                if after.fingerprint != model.fingerprint:
                    if refused or isinstance(error, ValueError):  # so it is someone else's work
                        raise Failed(CHANGED, STALE) from error
                    raise Failed("Google's answer was lost, and the file is neither as it was nor "
                                 f"as it had to become. {HISTORY}", UNSURE) from error  # fmt: skip
                again = isinstance(error, (ConnectionLost, HttpError)) and not refused
                if not again or attempt == ATTEMPTS:
                    if again or lost:
                        raise Failed("Google's answer was lost. The file is as it was, but the "
                                     f"change may still arrive. Look at it later. {HISTORY}",
                                     UNSURE) from error  # fmt: skip
                    said = (f" ({error.resp.status})" if isinstance(error, HttpError)
                            else f": {error}")  # fmt: skip
                    raise Failed(f"Google did not take the change{said}. The file is as it was"
                                 ) from error  # fmt: skip
                lost = True
                model = after  # nothing was changed, so ask again
                continue
            after = self._load(meta, sent=True)
            break
        self.touched[meta["id"]] = meta["id"]
        landed = self._landed(after, [self.items[i] for i in ids])
        if landed and isinstance(model, Book) and isinstance(after, Book):
            effects = after.side_effects(model, edits)
            if effects:
                return self._take_back(meta, model, ids, effects, outcome)
        if not landed:
            raise Failed(f"after the change the file is not exactly as expected. {HISTORY}",
                         UNSURE)  # fmt: skip
        if not isinstance(after, Book) and self._comments(meta["id"], sent=True) != notes:
            raise Failed(f"after the change its open comments are not the same. {HISTORY}",
                         UNSURE)  # fmt: skip
        self._settle(meta, after, ids, outcome)
        return after

    def _take_back(self, meta: Json, before: Book, ids: Sequence[str], effects: list[str],
                   outcome: str) -> Model:  # fmt: skip
        """A formula looked up or compared a text that was changed. The text goes back."""
        texts = [i for i in ids if self.items[i].proposal.operation == TEXT]
        looks = [i for i in ids if i not in texts]
        others = [e for i in looks for e in self.items[i].edits]
        trimmed = f"the result of a formula changed ({', '.join(effects[:3])}). {HISTORY}"
        if not texts:
            raise Failed(trimmed, UNSURE)
        stays = Failed(f"formulas gave other results ({', '.join(effects[:3])}), and the texts "
                       f"could not be put back. {HISTORY}", UNSURE)  # fmt: skip
        try:
            google.undo_texts(self.writer, meta, before,
                              [e for i in texts for e in self.items[i].edits],
                              self._still(meta, "canEdit"))  # fmt: skip
        except (
            ValueError,
            google.Stopped,
        ) as error:  # someone typed there, and that counts
            raise stays from error
        after = self._load(meta, sent=True)
        if after.fingerprint != before.expected(others):
            raise stays
        if isinstance(after, Book) and after.side_effects(before, others, always=True):
            raise Failed(trimmed, UNSURE)
        self._settle(meta, after, looks, outcome)
        where = ", ".join(effects[:3])
        self._set_all(texts, FAILED, f"the result of a formula changed ({where}), so the text was "
                      "put back")  # fmt: skip
        return after

    def _settle(
        self,
        meta: Json,
        after: Model,
        ids: Sequence[str],
        outcome: str = VERIFIED,
    ) -> None:
        """These are done. Other changes of the same file now have to be made in the file as
        it has become through them, and through nothing else."""
        if not ids:
            return
        olds = {self.items[i].state for i in ids}
        done = [e for i in ids for e in self.items[i].edits]
        moved, now = [], after.fingerprint
        for item in list(self.items.values()):
            if (item.proposal.file_id != meta["id"] or item.id in ids or item.resolved
                    or not item.edits or item.state not in olds):  # fmt: skip
                continue
            edits = shifted(item.edits, done)
            if edits is None or not after.holds(edits):
                moved.append(replace(item, outcome=STALE, detail=CHANGED))
            else:
                moved.append(replace(item, edits=tuple(edits), state=now))
        news = [replace(self.items[i], outcome=outcome, detail="") for i in ids]
        self.items |= {i.id: i for i in (*news, *moved)}
        self.ledger.save(self.review.id, *news, *moved)
        self.touched[meta["id"]] = meta["id"]

    # -- name and place -----------------------------------------------------------------

    def _rename(self, item: Item) -> None:
        p = item.proposal
        meta = self._open(p.file_id, "canRename")
        if meta["name"] != p.then:
            if meta["name"] != p.now:
                raise Failed("the file has another name by now",
                             UNSURE if item.outcome == SENT else STALE)  # fmt: skip
            if item.outcome == SENT and not self._never_arrived([item.id]):
                return
            self._free(meta.get("parents", []), p.then)
            self._set(item, SENT)
            still = self._still(meta, "canRename")

            def look(now: Json | None) -> str:
                other = now is not None and now["name"] != p.now
                return still(now) or ("the file has another name by now" if other else "")

            meta = self._last(lambda: google.rename(self.writer, p.file_id, p.then, look))
        elif item.outcome not in (SENT, UNSURE):
            raise Failed("the file has this name already", STALE)
        if meta.get("name") != p.then:
            raise Failed("Google did not take the new name",
                         FAILED if meta.get("name") == p.now else UNSURE)  # fmt: skip
        self.touched[p.file_id] = p.file_id
        self._set(item, VERIFIED)

    @staticmethod
    def _last(work: Callable[[], Json]) -> Json:
        try:
            return work()
        except google.Stopped as error:
            raise Failed(str(error), UNSURE if error.sent else STALE) from error

    def _free(self, folders: Sequence[str], name: str, but: str = "") -> None:
        for folder in folders:
            if set(google.namesakes(self.writer, folder, name)) - {but}:
                raise Failed(f"another file in that folder is already called '{name}'", CONFLICT)

    def _move(self, item: Item) -> None:
        p = item.proposal
        meta = self._open(p.file_id, "canMoveItemWithinDrive")
        if meta.get("parents") != [p.wanted]:
            if meta.get("parents") != [p.state]:
                raise Failed("the file is in another folder by now",
                             UNSURE if item.outcome == SENT else STALE)  # fmt: skip
            if item.outcome == SENT and not self._never_arrived([item.id]):
                return
            why = self._closed(p.state, p.wanted, p.then)
            if why:
                raise Failed(why, STALE)
            self._free([p.wanted], meta["name"])
            self._set(item, SENT)
            still = self._still(meta, "canMoveItemWithinDrive")

            def look(now: Json | None) -> str:  # the folder can have moved or been shared too
                return still(now) or self._closed(p.state, p.wanted, p.then)

            meta = self._last(lambda: google.move(self.writer, p.file_id, p.state, p.wanted, look))
        elif item.outcome not in (SENT, UNSURE):
            raise Failed("the file is in this folder already", STALE)
        if meta.get("parents") != [p.wanted]:
            raise Failed("Google did not move the file",
                         FAILED if meta.get("parents") == [p.state] else UNSURE)  # fmt: skip
        self.touched[p.file_id] = p.file_id
        why = self._closed(p.wanted, p.wanted)
        if why:
            raise Failed(f"the file was moved, and in the same moment its new folder changed: "
                         f"{why}. Look where the file is now", UNSURE)  # fmt: skip
        self._set(item, VERIFIED)

    def _closed(self, old: str, new: str, shown: str = "") -> str:
        """Why nothing may be moved into this folder, as both folders are now. ``shown`` is
        the path that was approved: another name or place can mean another purpose."""
        self.writer.known.clear()
        here, there = (google.details(self.writer, f) for f in (old, new))
        why = moving_changes_access(here, there)
        if not why and (outside := self.writer.why_outside(there or {})):
            why = outside.replace("it ", "the folder to move it to ", 1)
        if not why and shown and self.planner.said_path(there or {}, self.writer) != shown:
            why = "the folder to move it to has another name or place by now"
        return why

    # -- conversion ---------------------------------------------------------------------

    def _convert(self, item: Item, extras: Sequence[str]) -> None:
        """The Google file is made next to the Office file, under a name that says it is not
        finished. Only when it is complete and checked does the Office file go to the trash.
        Whatever goes wrong before that, the Office file stays, and the other one goes."""
        p, ids = item.proposal, [item.id, *extras]
        made = self.ledger.conversion(item.id)
        if made and made.state == "finished" and item.outcome != SENT:
            self._drop(item, "taken back by you")
            made = None
        source = google.details(self.writer, p.file_id)
        if made and made.state in ("verified", "trashing", "finished"):
            missing = [i for i in extras if self.items[i].outcome not in (SENT, UNSURE)]
            unwanted = [i for i in self._inside(p.file_id) if i not in extras]
            if source is None or source.get("trashed"):  # it cannot be made anew
                if unwanted:
                    change = self.items[unwanted[0]].proposal.change
                    raise Failed(f"the converted file holds a change that is not approved any "
                                 f"more ({change}). Take the Office file out of the trash, and "
                                 f"it is converted again without it: {p.url}", UNSURE)  # fmt: skip
                self._finish(item, [i for i in extras if i not in missing], made)
                self._set_all(missing, FAILED, "the file was a Google file already when this was "
                              "approved")  # fmt: skip
                return
            lapsed = [i for i in ids if i in self.unsupported]  # then the Office file stays
            if not (missing or unwanted or lapsed) and self._same_place(made, source):
                self._finish(item, extras, made)
                return
        why = self._why_not(source, "canTrash")
        if source is None or source.get("trashed"):
            left = google.staged(self.writer, item.id)
            if left:
                why += (f". The converted file, not checked, is '{left[0]['name']}'. To keep it, "
                        "take 'CONVERTING' out of its name")  # fmt: skip
            raise Failed(why, DEPENDS if left else STALE)
        self._discard(item)
        if why:
            raise Failed(why, STALE)
        begun = [i for i in ids if self.items[i].outcome == SENT]
        if len(self._never_arrived(begun)) < len(begun):
            if any(self.items[i].outcome == STALE for i in begun):  # or else it is not known yet
                self._set_all([i for i in ids if self.items[i].outcome == PENDING], STALE,
                              "a change that was approved with it no longer follows from the "
                              "files that are left")  # fmt: skip
            return
        self._open(p.file_id, "canTrash")  # it may be in another folder by now
        data, why, facts = self.planner.convertible(source, self.writer, self._look(p.file_id))
        if source.get("md5Checksum") != p.state:
            raise Failed(CHANGED, STALE)
        if why or facts is None:
            raise Failed(why, STALE)
        name = google_name(source["name"])
        self._free(source.get("parents", []), name, p.file_id)
        self._set_all(ids, SENT)
        try:
            new = self._stage(item, source, name, data)
            staged = Conversion(item.id, p.file_id, new["id"], "staged")
            self.ledger.set_conversion(staged)
            model = self._load(new)
            self.ledger.set_conversion(replace(staged, content=_seal(model)))
            wrong = office.differences(
                facts, data, google.raw(self.writer, new, self._look(new["id"])), new
            )
            if new.get("parents") != source.get("parents"):
                wrong.append("the folder")
            if wrong:
                raise Failed(f"Google's version is not the same: {', '.join(wrong)}")
            if extras:
                self._place(model, extras)
                model = self._send_staged(new, model, extras)
        except ConnectionLost:
            raise
        except DriveError:
            if not self.ledger.conversion(item.id) and not google.staged(self.writer, item.id):
                self._set_all(ids, PENDING)  # refused, so nothing was made
            raise
        except Exception as error:  # whatever it is, the Office file is the one that counts
            self._discard(item, fresh=True)
            said = f"Google answered {error.resp.status}" if isinstance(error, HttpError) else error
            raise Failed(f"{said}. The Office file was kept") from error
        done = Conversion(item.id, p.file_id, new["id"], "verified", _seal(model))
        self.ledger.set_conversion(done)
        self._finish(item, extras, done)

    def _stage(self, item: Item, source: Json, name: str, data: bytes) -> Json:
        target = office.TARGETS[source["mimeType"]]
        still = self._still(source, "canTrash")

        def look(now: Json | None) -> str:
            why = still(now)
            changed = now is not None and now.get("md5Checksum") != source.get("md5Checksum")
            return why or (CHANGED if changed else "")

        for attempt in range(1, ATTEMPTS + 1):
            try:
                return google.stage(self.writer, item.id, source, name, target, data, look)
            except google.Stopped as error:
                raise Failed(str(error)) from error
            except StorageFull as error:
                raise Failed("the storage of this Google account is full") from error
            except (ConnectionLost, HttpError) as error:
                lost = isinstance(error, ConnectionLost) or error.resp.status in SERVER_ERRORS
                if not lost:
                    raise
                made = google.wait_for_staged(self.writer, item.id)
                if made:
                    return made
                if attempt == ATTEMPTS:
                    raise Failed("Google did not convert the file") from error
        raise AssertionError("unreachable")

    def clear_copies(self, item: Item, good: str) -> list[str]:
        """Google can make a file, lose the answer and not list the file for a while. Then
        there are two, and only one of them counts. The names of those that someone worked
        in, which stay."""
        kept = []
        for meta in google.staged(self.writer, item.id):
            if meta["id"] == good or not google.is_ours(meta, item.id):
                continue
            try:
                if self._why_not(meta, "canTrash") or not self._untouched(item, meta):
                    raise Failed("it stays")
                self._throw(item, meta["id"], "made twice, and in the trash")
            except Failed:
                kept.append(meta["name"])
        return kept

    def _throw(self, item: Item, fid: str, what: str) -> None:
        """A converted file that does not count goes to the trash. Its ID stays in the record."""
        copy = Conversion(item.id, item.proposal.file_id, fid, "staged")
        self.ledger.note_copy(copy, self.review.id, what)

        def look(now: Json | None) -> str:
            """That this tool made it is not enough: it also has to be where it may work."""
            if now is None or not google.is_ours(now, item.id):
                return SOMEONE.format(now["name"] if now else "")
            office_file = google.details(self.writer, item.proposal.file_id)
            if office_file is None or office_file.get("trashed"):
                return (f"the Office file is gone or in the trash, so '{now['name']}' was kept. To "
                        "use it, take 'CONVERTING' out of its name")  # fmt: skip
            why = self._why_not(now, "canTrash")
            return why and LEFT.format(why, now["name"])

        self._last(lambda: google.trash(self.writer, fid, look))

    def _bring_back(self, fid: str, made: str) -> str:
        """Take the Office file out of the trash, where this tool put it. Why that was not
        possible, or ""."""

        def look(now: Json | None) -> str:
            if now is None:
                return "the file is gone"
            self.writer.known.clear()
            return self.writer.why_outside(now | {"trashed": False}).replace("it ", "the file ", 1)

        try:
            back = google.restore(self.writer, fid, look)
        except google.Stopped as error:
            return str(error)
        if back.get("trashed", not back):
            return "Google left it there"
        self._follow(made, fid)
        return ""

    def _call_off(self, item: Item, made: Conversion) -> None:
        """A conversion that was begun is rejected now. What this tool did for it is undone."""
        fid = item.proposal.file_id
        source = google.details(self.writer, fid)
        if source and source.get("trashed") and made.state == "trashing":
            left = self._bring_back(fid, made.made)
            if left:
                raise Failed(f"the Office file is still in the trash: {left}. Restore it "
                             f"yourself: {item.proposal.url}", UNSURE)  # fmt: skip
            source = google.details(self.writer, fid)
        if source and not source.get("trashed"):
            self._discard(item)
        self._set(item, TURNED_DOWN)

    def _same_place(self, made: Conversion, source: Json) -> bool:
        new = google.details(self.writer, made.made)
        return new is None or bool(new.get("trashed")) or new.get("parents") == source["parents"]

    def _discard(self, item: Item, fresh: bool = False) -> None:
        """Files that a run made for this conversion and did not finish. One that someone may
        have worked in stays. ``fresh``: this run made it, a moment ago."""
        made = self.ledger.conversion(item.id)
        ids = {f["id"] for f in google.staged(self.writer, item.id)}
        for fid in ids | ({made.made} if made else set()):
            meta = google.details(self.writer, fid)
            if meta and not meta.get("trashed") and google.is_ours(meta, item.id):
                source = google.details(self.writer, item.proposal.file_id)
                if source is None or source.get("trashed"):  # then this one is all there is
                    raise Failed(f"the Office file is gone or in the trash, so '{meta['name']}' "
                                 "was kept. It was not checked. To use it, take 'CONVERTING' out "
                                 "of its name", UNSURE)  # fmt: skip
                never_read = made is not None and made.made == fid and not made.content
                if not (fresh and never_read) and not self._untouched(item, meta):
                    raise Failed(SOMEONE.format(meta["name"]))
                self._throw(item, fid, "not finished, and in the trash")
            self._follow(fid, item.proposal.file_id)
        self.ledger.forget_conversion(item.id)
        self._empty(item)

    def _drop(self, item: Item, what: str) -> None:
        made = self.ledger.conversion(item.id)
        if made:
            self._follow(made.made, item.proposal.file_id)
        self.ledger.drop_conversion(item.id, self.review.id, what)
        self._empty(item)

    def _inside(self, fid: str) -> list[str]:
        """The changes that were written into the converted file. Someone may have decided
        otherwise since."""
        mine = [i for i in self.items.values() if i.proposal.file_id == fid]
        return [i.id for i in mine if i.proposal.with_conversion and i.expected]

    def _empty(self, item: Item) -> None:
        """That converted file does not count any more, so nothing is in it."""
        news = [replace(self.items[i], expected="") for i in self._inside(item.proposal.file_id)]
        self.items |= {n.id: n for n in news}
        self.ledger.save(self.review.id, *news)

    def _untouched(self, item: Item, meta: Json) -> bool:
        """Is this unfinished file just as this tool left it? If a run stopped before it wrote
        down how that was, the file has to be the same as the Office file."""
        fid, made = item.proposal.file_id, self.ledger.conversion(item.id)
        known = {i.expected.partition(" ")[0] for i in self.items.values()
                 if i.proposal.file_id == fid}  # fmt: skip
        read = made is not None and made.made == meta["id"] and bool(made.content)
        if made:
            known.add(made.content.partition(" ")[0])
        try:
            if self._load(meta).fingerprint in known - {""}:
                return True
            source = None if read else google.details(self.writer, fid)
            if source is None:
                return False
            request = self.writer.drive.files().get_media(fileId=fid)
            data = self.writer.execute(request, before=self._look(fid))
            facts = office.read(source, data, self.planner.drive.max_rows)
            now = google.raw(self.writer, meta, self._look(meta["id"]))
            return not office.differences(facts, data, now, meta)
        except Failed as error:  # one of the two left My Drive
            raise Failed(LEFT.format(error, meta["name"])) from error
        except DriveError:
            raise
        except HttpError as error:
            if error.resp.status in SERVER_ERRORS:
                raise
            return False
        except Exception:  # what cannot be compared is not thrown away
            return False

    def _place(self, model: Model, extras: Sequence[str]) -> None:
        """Find in the Google file what was approved in the Office file: the same change of
        the same paragraph."""
        if model.blocked:
            raise Failed(model.blocked)
        for i in extras:
            p = self.items[i].proposal
            spots = model.spots(p.check, p.value, p.wanted)
            if p.operation == TEXT:
                spots = [s for s, content in zip(spots, telling(spots), strict=True)
                         if content == p.content]  # fmt: skip
            else:  # "everywhere in the file"
                spots = [s for s in spots if s.edits] if all(s.edits for s in spots) else []
            if not spots or (p.operation == TEXT and len(spots) > 1) or not spots[0].edits:
                raise Failed(f"the approved change '{p.change}' has no clear place in it")
            self.items[i] = replace(self.items[i], state=model.fingerprint,
                                    edits=tuple(e for s in spots for e in s.edits))  # fmt: skip
        if clashes([(i, e) for i in extras for e in self.items[i].edits]):
            raise Failed("two approved changes are about the same place")

    def _send_staged(self, new: Json, model: Model, extras: Sequence[str]) -> Model:
        """The same way of writing and checking as in any other file. But these changes are
        not finished before the whole conversion is."""
        after = self._send(new, model, extras, SENT)
        self.touched.pop(new["id"], None)
        failed = [self.items[i] for i in extras if self.items[i].outcome != SENT]
        if failed:
            raise Failed(failed[0].detail)
        return after

    def _intact(self, item: Item, made: Conversion, source: Json | None) -> Json:
        """The converted file, if it still is what was checked: the same content, with the
        same owner, in the same folder, of the right type. This is asked each time, also when
        an earlier run was interrupted, because only then may the Office file go."""
        new = google.details(self.writer, made.made)
        if new is None or new.get("trashed"):
            raise Failed("the converted file is gone")
        folders = source.get("parents", []) if source else [item.proposal.home]
        name = google_name(source["name"] if source else item.proposal.name)
        why = self._why_not(new, "canEdit")
        if new["mimeType"] != item.proposal.wanted:
            why = "it is of another type"
        elif new.get("parents") != folders:
            why = "it is in another folder"
        elif new["name"] not in (name, STAGED + name):
            why = "it has another name"
        if not why and _seal(self._load(new)) != made.content:
            why = "its content is not what was checked"
        if why:
            raise Failed(f"{SOMEONE.format(new['name'])} ({why})")
        return new

    def _finish(self, item: Item, extras: Sequence[str], made: Conversion) -> None:
        """Both files are looked at again right before the Office file goes: someone may
        have worked in either of them while the other was being made. And the new one once
        more right after, while the Office file can still come back."""
        p = item.proposal
        source = google.details(self.writer, p.file_id)
        if source is None or source.get("trashed"):
            if source and made.state == "trashing" and source.get("md5Checksum") != p.state:
                said = "someone changed the Office file right before it went to the trash"
                left = self._bring_back(
                    p.file_id, made.made
                )  # put there by a run that did not get to look
                if left:
                    raise Failed(f"{said}. It is still there: {left}. Restore it yourself: {p.url}",
                                 UNSURE)  # fmt: skip
                raise Failed(f"{said}. It was taken out again")
            try:
                self._intact(item, made, source)
            except Failed as error:
                raise Failed(f"{error}. The Office file {p.url} is in the trash of your Drive, "
                             "where you can restore it for 30 days", UNSURE) from error  # fmt: skip
        else:
            self._put_away(item, made, source)
        name = google_name(source["name"] if source else p.name)
        try:
            new = google.unveil(self.writer, made.made, name, lambda m: self._why_not(m, "canEdit"))
        except google.Stopped as error:
            raise Failed(f"the converted file did not get its name: {error}", UNSURE) from error
        if new.get("name") != name or new.get("trashed"):
            raise Failed("the converted file did not get its name. Rename it yourself", UNSURE)
        self._follow(p.file_id, made.made)
        self.ledger.set_conversion(replace(made, state="finished"))
        self.touched[p.file_id] = made.made
        self._set_all([item.id, *extras], VERIFIED, f"the Google file is {new.get('webViewLink')}")

    def _put_away(self, item: Item, made: Conversion, source: Json) -> None:
        """The Office file goes to the trash, if nothing speaks against it."""
        p = item.proposal
        new = google.details(self.writer, made.made)
        if new is None or new.get("trashed"):
            self._drop(item, "gone before it was finished")
            raise Failed("the converted file is gone. The Office file was kept")
        why = self._why_not(source, "canTrash")
        noted = {}
        if not why:
            try:
                noted = self._comments(p.file_id, resolved=True)
            except Failed as error:
                why = str(error)
        if source.get("md5Checksum") != p.state or source.get("shared") or noted:
            why = why or CHANGED
        if new.get("parents") != source.get("parents"):
            why = why or "the file was moved in the meantime"
        if why:
            self._discard(item)
            raise Failed(f"{why}. It was kept", STALE)
        self._intact(item, made, source)
        try:
            self._free(source.get("parents", []), google_name(source["name"]), p.file_id)
        except Failed:
            self._discard(item)
            raise
        kept = self.clear_copies(item, made.made)
        if kept:
            raise Failed(SOMEONE.format(kept[0]))
        self.ledger.set_conversion(replace(made, state="trashing"))
        self._follow(p.file_id, made.made)  # so that the trash is not taken for a loss

        def look(now: Json | None) -> str:
            why = self._still(source, "canTrash")(now)
            if not why and now and (now.get("md5Checksum") != p.state or now.get("shared")):
                why = CHANGED
            return why

        try:
            now = google.trash(self.writer, p.file_id, look)
        except google.Stopped as error:
            self._discard(item)
            raise Failed(f"{error}. It was kept", STALE) from error
        except HttpError as error:
            if error.resp.status not in SERVER_ERRORS:
                self._discard(item)
                raise Failed("Google did not let the Office file go to the trash. It was kept"
                             ) from error  # fmt: skip
            raise
        if now and not now.get("trashed"):
            raise Failed("Google has not moved the Office file to the trash yet. Run drivenorm "
                         "preview and apply again to finish", UNSURE)  # fmt: skip
        try:
            if now and now.get("md5Checksum") != p.state:
                raise Failed("someone changed the Office file a moment ago")
            self._intact(item, made, source)
        except Failed as error:
            left = self._bring_back(p.file_id, made.made)
            if left:
                raise Failed(f"{error}. The Office file {p.url} is in the trash of your Drive: "
                             f"{left}. Restore it yourself", UNSURE) from error  # fmt: skip
            raise Failed(f"{error}. The Office file was taken out of the trash again") from error
