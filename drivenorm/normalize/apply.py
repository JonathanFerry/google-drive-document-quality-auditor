"""Carry out what was approved, and nothing else.

For each file: look whether it is still as it was when the change was proposed, work out
what it has to be afterwards, note that, write, read the file again and compare. The note
comes before the writing. So after a crash or a lost answer the next run can tell from the
file itself whether the change was made, and does not make it twice.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from googleapiclient.errors import HttpError

from drivenorm.drive import SERVER_ERRORS, ConnectionLost, Drive, DriveError, Json, StorageFull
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
    VERIFIED,
    Item,
)
from drivenorm.normalize.review import Answers
from drivenorm.readers.local import Unreadable

ATTEMPTS = 3
SIZES = ("row height", "narrow column")
HISTORY = "To go back, open the file in Google and choose File > Version history"
CHANGED = "the file has changed since this was proposed"


class Failed(Exception):
    """This file was not changed as it should be, said in plain words. ``outcome`` is what
    becomes of its changes."""

    def __init__(self, why: str, outcome: str = FAILED) -> None:
        super().__init__(why)
        self.outcome = outcome


SOMEONE = (
    "someone changed the converted file '{}' before it was finished, or it could not be compared. "
    "Look at both files. Keep the one you want, without 'CONVERTING' in its name, and move the "
    "other to the trash"
)


@dataclass
class Choice:
    """The decisions, checked, before anything is done."""

    items: list[Item]
    problems: list[str] = field(default_factory=list)
    policy: str = ""

    @property
    def code(self) -> str:
        """Stands for exactly these decisions. apply only takes the code of the last
        preview, so nothing is done that was not shown."""
        return digest([self.policy, sorted((i.id, i.decision) for i in self.items)])[:8]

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
                 planner: Planner) -> None:  # fmt: skip
        self.reader, self._writer, self.ledger = reader, writer, ledger
        self.review, self.planner = review, planner
        self.items: dict[str, Item] = {}
        self.touched: dict[str, str] = {}  # files that were changed, and what became of them

    @property
    def writer(self) -> Drive:
        return self._writer()

    def run(self, choice: Choice, still_there: Callable[[Item], str]) -> list[Item]:
        self.items = {i.id: i for i in choice.items}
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
            self._fail(ids, f"Google answered {error.resp.status}", FAILED)
        except ValueError as error:
            self._fail(ids, str(error), FAILED)
        except DriveError:
            raise
        except Exception as error:  # one odd file must not keep the others waiting for good
            self._fail(ids, f"an unexpected problem ({type(error).__name__}: {error}). {HISTORY}",
                       FAILED)  # fmt: skip

    def _fail(self, ids: Sequence[str], why: str, outcome: str) -> None:
        self._set_all([i for i in ids if not self.items[i].resolved], outcome, why)

    def _open(self, fid: str, capability: str) -> Json:
        meta = google.details(self.writer, fid)
        why = google.why_not(meta, capability)
        if why or meta is None:
            raise Failed(why)
        return meta

    # -- content ------------------------------------------------------------------------

    def _content(self, fid: str, ids: list[str]) -> None:
        meta = self._open(fid, "canEdit")
        model = google.load(self.writer, meta)
        sent = [i for i in ids if self.items[i].outcome == SENT]
        if sent:  # by a run that did not get to look
            items = [self.items[i] for i in sent]
            if self._landed(model, items):
                results = items[0].expected.partition(" ")[2]
                if isinstance(model, Book) and results != model.results(
                    [e for i in items for e in i.edits]
                ):
                    self._fail(sent, f"the result of a formula changed. {HISTORY}", FAILED)
                    return
                self._settle(meta, model, sent)
                ids = [i for i in ids if i not in sent]
        ready = []
        for i in ids:
            item = self.items[i]
            if item.state != model.fingerprint or not model.holds(item.edits) or model.blocked:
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
        notes = {} if isinstance(model, Book) else google.comments(self.writer, meta["id"])
        results = f" {model.results(edits)}" if isinstance(model, Book) else ""
        self._set_all(ids, SENT, expected=expected + results)
        for attempt in range(1, ATTEMPTS + 1):
            unclear = False
            try:
                google.edit(self.writer, meta, model, edits)
            except (ConnectionLost, HttpError) as error:
                unclear = isinstance(error, ConnectionLost) or error.resp.status in SERVER_ERRORS
                after = google.load(self.writer, meta)
                if self._landed(after, [self.items[i] for i in ids]):
                    break
                if after.fingerprint != model.fingerprint:
                    raise Failed(CHANGED, STALE) from error
                if not unclear or attempt == ATTEMPTS:
                    said = f" ({error.resp.status})" if isinstance(error, HttpError) else ""
                    raise Failed(f"Google did not take the change{said}. The file is as it was"
                                 ) from error  # fmt: skip
                model = after  # nothing was changed, so ask again
                continue
            after = google.load(self.writer, meta)
            break
        self.touched[meta["id"]] = meta["id"]
        landed = self._landed(after, [self.items[i] for i in ids])
        if landed and isinstance(model, Book) and isinstance(after, Book):
            effects = after.side_effects(model, edits)
            if effects:
                return self._take_back(meta, model, ids, effects, outcome)
        if not landed:
            raise Failed(f"after the change the file is not exactly as expected. {HISTORY}")
        if not isinstance(after, Book) and google.comments(self.writer, meta["id"]) != notes:
            raise Failed(f"after the change its open comments are not the same. {HISTORY}")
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
            raise Failed(trimmed)
        google.undo_texts(self.writer, meta, before,
                          [e for i in texts for e in self.items[i].edits])  # fmt: skip
        after = google.load(self.writer, meta)
        if isinstance(after, Book) and after.side_effects(before, others):
            raise Failed(trimmed)
        if after.fingerprint != before.expected(others):
            raise Failed(f"formulas gave other results, and the texts could not be put back. "
                         f"{HISTORY}")  # fmt: skip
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
        moved = []
        for item in list(self.items.values()):
            if (item.proposal.file_id != meta["id"] or item.id in ids or item.resolved
                    or not item.edits or item.state not in olds):  # fmt: skip
                continue
            edits = shifted(item.edits, done)
            if edits is None or not after.holds(edits):
                moved.append(replace(item, outcome=STALE, detail=CHANGED))
            else:
                moved.append(replace(item, edits=tuple(edits), state=after.fingerprint))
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
                raise Failed("the file has another name by now", STALE)
            self._free(meta.get("parents", []), p.then)
            self._set(item, SENT)
            meta = self._try(lambda: google.rename(self.writer, p.file_id, p.then), p.file_id,
                             lambda m: m.get("name") == p.then)  # fmt: skip
        elif item.outcome != SENT:
            raise Failed("the file has this name already", STALE)
        if meta.get("name") != p.then:
            raise Failed("Google did not take the new name")
        self.touched[p.file_id] = p.file_id
        self._set(item, VERIFIED)

    def _try(self, work: Callable[[], None], fid: str, done: Callable[[Json], bool]) -> Json:
        """A request that is sent again after a lost answer can be refused because the first
        one was carried out. So the file is what counts."""
        refused: HttpError | None = None
        try:
            work()
        except HttpError as error:
            refused = error
        meta = google.details(self.writer, fid) or {}
        if refused and not done(meta):
            raise refused
        return meta

    def _free(self, folders: Sequence[str], name: str, but: str = "") -> None:
        for folder in folders:
            if set(google.namesakes(self.writer, folder, name)) - {but}:
                raise Failed(f"another file in that folder is already called '{name}'", CONFLICT)

    def _move(self, item: Item) -> None:
        p = item.proposal
        meta = self._open(p.file_id, "canMoveItemWithinDrive")
        if meta.get("parents") != [p.wanted]:
            if meta.get("parents") != [p.state]:
                raise Failed("the file is in another folder by now", STALE)
            old, new = (google.details(self.writer, f) for f in (p.state, p.wanted))
            why = moving_changes_access(old, new)
            if why:
                raise Failed(why, STALE)
            self._free([p.wanted], meta["name"])
            self._set(item, SENT)
            meta = self._try(lambda: google.move(self.writer, p.file_id, p.state, p.wanted),
                             p.file_id, lambda m: m.get("parents") == [p.wanted])  # fmt: skip
        elif item.outcome != SENT:
            raise Failed("the file is in this folder already", STALE)
        if meta.get("parents") != [p.wanted]:
            raise Failed("Google did not move the file")
        self.touched[p.file_id] = p.file_id
        self._set(item, VERIFIED)

    # -- conversion ---------------------------------------------------------------------

    def _convert(self, item: Item, extras: Sequence[str]) -> None:
        """The Google file is made next to the Office file, under a name that says it is not
        finished. Only when it is complete and checked does the Office file go to the trash.
        Whatever goes wrong before that, the Office file stays, and the other one goes."""
        p, ids = item.proposal, [item.id, *extras]
        made = self.ledger.conversion(item.id)
        if made and made.state == "finished" and item.outcome != SENT:
            self.ledger.drop_conversion(item.id)  # the person took that one back
            made = None
        source = google.details(self.writer, p.file_id)
        if made and made.state in ("verified", "finished"):
            missing = [i for i in extras if self.items[i].outcome != SENT]
            if source is None or source.get("trashed"):  # it cannot be made anew
                self._finish(item, [i for i in extras if i not in missing], made)
                self._set_all(missing, FAILED, "the file was a Google file already when this was "
                              "approved")  # fmt: skip
                return
            if not missing and self._same_place(made, source):
                self._finish(item, extras, made)
                return
        why = google.why_not(source, "canTrash")
        if source is None or source.get("trashed"):
            left = google.staged(self.writer, item.id)
            if left:
                why += (f". The converted file, not checked, is '{left[0]['name']}'. To keep it, "
                        "take 'CONVERTING' out of its name")  # fmt: skip
            raise Failed(why, STALE)
        self._discard(item)
        if why:
            raise Failed(why, STALE)
        data, why, facts = self.planner.convertible(source, self.writer)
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
            model = google.load(self.writer, new)
            self.ledger.set_conversion(replace(staged, content=model.fingerprint))
            wrong = office.differences(facts, data, google.raw(self.writer, new), new)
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
        done = Conversion(item.id, p.file_id, new["id"], "verified", model.fingerprint)
        self.ledger.set_conversion(done)
        self._finish(item, extras, done)

    def _stage(self, item: Item, source: Json, name: str, data: bytes) -> Json:
        target = office.TARGETS[source["mimeType"]]
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return google.stage(self.writer, item.id, source, name, target, data)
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
            if self._untouched(item, meta):
                google.trash(self.writer, meta["id"])
            else:
                kept.append(meta["name"])
        return kept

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
                never_read = made is not None and made.made == fid and not made.content
                if not (fresh and never_read) and not self._untouched(item, meta):
                    raise Failed(SOMEONE.format(meta["name"]))
                google.trash(self.writer, fid)
        self.ledger.drop_conversion(item.id)

    def _untouched(self, item: Item, meta: Json) -> bool:
        """Is this unfinished file just as this tool left it? If a run stopped before it wrote
        down how that was, the file has to be the same as the Office file."""
        fid, made = item.proposal.file_id, self.ledger.conversion(item.id)
        known = {i.expected.partition(" ")[0] for i in self.items.values()
                 if i.proposal.file_id == fid}  # fmt: skip
        read = made is not None and made.made == meta["id"] and bool(made.content)
        if made:
            known.add(made.content)
        try:
            if google.load(self.writer, meta).fingerprint in known - {""}:
                return True
            source = None if read else google.details(self.writer, fid)
            if source is None:
                return False
            data = self.writer.execute(self.writer.drive.files().get_media(fileId=fid))
            facts = office.read(source, data, self.planner.drive.max_rows)
            return not office.differences(facts, data, google.raw(self.writer, meta), meta)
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
            if len(spots) != 1 or not spots[0].edits:
                raise Failed(f"the approved change '{p.change}' has no clear place in it")
            self.items[i] = replace(self.items[i], edits=spots[0].edits, state=model.fingerprint)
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

    def _finish(self, item: Item, extras: Sequence[str], made: Conversion) -> None:
        """Both files are looked at again right before the Office file goes: someone may
        have worked in either of them while the other was being made."""
        p = item.proposal
        new = google.details(self.writer, made.made)
        source = google.details(self.writer, p.file_id)
        alive = source is not None and not source.get("trashed")
        if new is None or new.get("trashed"):
            self.ledger.drop_conversion(item.id)
            raise Failed("the converted file is gone. " + (
                "The Office file was kept" if alive else "The Office file is in the trash, where "
                "you can restore it"))  # fmt: skip
        if source is not None and alive:
            if google.load(self.writer, new).fingerprint != made.content:
                raise Failed(SOMEONE.format(new["name"]))
            why = google.why_not(source, "canTrash")
            noted = google.comments(self.writer, p.file_id, resolved=True)
            if source.get("md5Checksum") != p.state or source.get("shared") or noted:
                why = why or CHANGED
            if new.get("parents") != source.get("parents"):
                why = why or "the file was moved in the meantime"
            if why:
                self._discard(item)
                raise Failed(f"{why}. It was kept", STALE)
            try:
                self._free(source.get("parents", []), google_name(source["name"]), p.file_id)
            except Failed:
                self._discard(item)
                raise
            kept = self.clear_copies(item, made.made)
            if kept:
                raise Failed(SOMEONE.format(kept[0]))
            try:
                google.trash(self.writer, p.file_id)
            except HttpError as error:
                if error.resp.status not in SERVER_ERRORS:
                    self._discard(item)
                    raise Failed("Google did not let the Office file go to the trash. It was kept"
                                 ) from error  # fmt: skip
                raise
            now = google.details(self.writer, p.file_id)
            if now is not None and not now.get("trashed"):
                raise ConnectionLost("Google has not moved the Office file to the trash yet. Run "
                                     "drivenorm preview and apply again to finish")  # fmt: skip
        name = google_name(source["name"]) if source else google_name(p.name)
        if new["name"] != name:
            google.unveil(self.writer, made.made, name)
        new = google.details(self.writer, made.made) or {}
        if new.get("name") != name or new.get("trashed"):
            raise Failed("the converted file did not get its name. Rename it yourself")
        self.ledger.set_conversion(replace(made, state="finished"))
        self.touched[p.file_id] = made.made
        self._set_all([item.id, *extras], VERIFIED, f"the Google file is {new.get('webViewLink')}")
