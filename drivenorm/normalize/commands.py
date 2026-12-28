"""The commands review, preview, apply, rejections and history."""

from __future__ import annotations

import secrets
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from googleapiclient.errors import HttpError

from drivenorm.audit import run_audit
from drivenorm.compare import RULE, Finding, judge
from drivenorm.drive import ConnectionLost, DriveError, Json, OutOfScope, file_id
from drivenorm.facts import Place
from drivenorm.normalize import google, review
from drivenorm.normalize.apply import MOVED, NOT_KNOWN, UNSUPPORTED, Applier, Choice, choose
from drivenorm.normalize.ledger import CLOSING, DROPPED, MAKING, OPEN, Ledger, Review
from drivenorm.normalize.models import LISTED, digest, told
from drivenorm.normalize.office import TARGETS
from drivenorm.normalize.plan import SETTABLE, Planner
from drivenorm.normalize.proposal import (
    ANEW,
    CONVERT,
    DONE,
    MANUAL,
    MOVE,
    PENDING,
    REJECTED,
    RENAME,
    REPLACED,
    SENT,
    STALE,
    TURNED_DOWN,
    VERIFIED,
    Item,
    Proposal,
)
from drivenorm.readers.local import Unreadable
from drivenorm.report import printable
from drivenorm.scan import refresh_scope, scan
from drivenorm.store import FileStatus, now, status_of

if TYPE_CHECKING:
    from drivenorm.cli import Session

SHOWN = 20
ONLY_RULES = ", only by your rules"
BACK = (
    "Move it back into a folder of your own My Drive, or give the review up with drivenorm "
    "review --give-up"
)
NONE_OPEN = "There is no open review. Start one with: drivenorm review --all"
SAID_DECISION = {
    "approved": "approved",
    "rejected": "rejected",
    "later": "for manual review",
    "done": "done manually",
    "": "pending",
}


def _say(text: str = "") -> None:
    print(printable(text))


def _policy(session: Session) -> str:
    """The rules and the recorded baseline that a review follows from. Files that left the
    Drive since are taken out of the baseline without making it another one: see _supported."""
    info = session.baseline_info()
    rules = session.baseline().rules.fingerprint
    return digest([rules, info.first_id if info else ""])


def _planner(session: Session, ledger: Ledger) -> Planner:
    return Planner(session.drive, session.baseline(), {r[0] for r in ledger.rejections()})


def _font(session: Session) -> str:
    norm = session.baseline().norm("sheet", "font")
    return norm.value if norm else "Arial"


# -- review ----------------------------------------------------------------------------------


def run_review(session: Session, targets: Sequence[str], folder: str | None, everything: bool,
               rules_only: bool) -> int:  # fmt: skip
    ledger = session.ledger
    with ledger.working():
        current = ledger.review()
        if current and current.state == MAKING:
            _write(session, ledger, current)
            return 0
        if current:
            raise DriveError(
                f"A review is open: {current.link}\nDecide there, then run drivenorm preview. To "
                "give it up: drivenorm review --give-up"
            )
        if not (targets or folder or everything):
            raise DriveError("Say what to review: links, --folder PATH or --all")
        ids = {file_id(t) for t in targets}
        if not session.baseline_info():
            raise DriveError("No baseline yet. Run: drivenorm learn")
        scan(session.drive, session.store)
        prefix = folder.strip("/") + "/" if folder else ""
        files = [
            f
            for f in session.store.files()
            if everything or f.file_id in ids or (prefix and f.path.startswith(prefix))
        ]
        if not files or ids - {f.file_id for f in files}:
            raise DriveError("Only files of your own that can be read can be reviewed")
        plan = _planner(session, ledger).plan(files, _findings(session, files, rules_only))
        for line in plan.unread.values():
            _say(f"  not proposed: {line}")
        if plan.skipped:
            _say(f"{plan.skipped:,} left out, because you rejected them and nothing has changed")
        if not plan.items:
            _say("There is nothing to propose")
            return 1 if plan.unread else 0
        scope = "whole Drive" if everything else f"folder {folder}" if folder else "single files"
        scope += ONLY_RULES if rules_only else ""
        title = f"Review of changes {datetime.now():%Y-%m-%d %H.%M}"
        new = Review(secrets.token_hex(8), now(), MAKING, title, "", "", scope, _policy(session))
        ledger.start(new, plan.items)  # before the Sheet: a Sheet alone would mean nothing
        _write(session, ledger, new)
        return 1 if plan.unread else 0


def _findings(session: Session, files: Sequence[FileStatus], rules_only: bool = False
              ) -> list[Finding]:  # fmt: skip
    baseline, info = session.learned()
    audit = run_audit("", files, baseline, info, max_rows=session.max_rows,
                      duplicates=True)  # fmt: skip
    if audit.missed:
        _say(f"{audit.missed:,} files could not be read, so nothing is proposed for them")
    return [f for f in audit.findings if f.basis == RULE or not rules_only]


def _write(session: Session, ledger: Ledger, current: Review) -> None:
    items = ledger.items(current.id)
    fid, link = review.write(session.drive, current, items, _font(session))
    session.store.add_report(fid)
    ledger.update(current, sheet_id=fid, link=link, state=OPEN)
    by_hand = sum(i.proposal.operation == MANUAL for i in items)
    _say(
        f"{len(items) - by_hand:,} changes proposed and {by_hand:,} left for you to do by hand, in "
        f"{len({i.proposal.file_id for i in items}):,} files. No file was changed"
    )
    _say(f"Decide here: {link}")
    _say("Then run: drivenorm preview")


def give_up(session: Session) -> int:
    ledger = session.ledger
    with ledger.working():
        current = ledger.review()
        if current and current.state == MAKING:
            left = review.abandon(session.drive, current)
            ledger.finish(current, DROPPED)
            _say(f"The review was given up. {left}".strip())
            return 0
        current = _open(ledger)
        if _half_done(ledger.items(current.id)):
            raise DriveError("A change was sent and not checked yet. Run drivenorm preview, then "
                             "drivenorm apply, before you give this review up")  # fmt: skip
        if current.sheet_id:
            left = review.remove(session.drive, current)
            if left:
                _say(f"The Sheet was not moved to the trash: {left}")
        ledger.finish(current, DROPPED)
        _say("The review was given up. No file was changed by that")
    return 0


def renew(session: Session) -> int:
    """Propose anew what is out of date, failed or in conflict."""
    ledger = session.ledger
    with ledger.working():
        current = _open(ledger)
        _in_reach(session, current)
        refresh_scope(session.drive, session.store)
        _same_policy(session, current)
        items = ledger.items(current.id)
        chosen = {i.id: i for i in _choice(session, current, items).items}
        items = list(chosen.values())  # with the decisions as they are now
        for i in items:  # what was turned down stays turned down
            if i.decision == REJECTED and not i.resolved and i.outcome != SENT:
                ledger.reject(i.proposal)
                chosen[i.id] = replace(i, outcome=TURNED_DOWN, detail="")
                ledger.save(current.id, chosen[i.id])
        items = list(chosen.values())
        redo = {i.proposal.file_id for i in items if i.outcome in ANEW}
        redo |= {c.made for c in ledger.conversions() if c.source in redo and c.state == "finished"}
        if not redo:
            later = [i for i in items if i.batch > 1]  # rows an interrupted run did not write
            review.add(session.drive, current, items, later)
            _say("Nothing is out of date")
            return 0
        scan(session.drive, session.store)
        files = [f for f in session.store.files() if f.file_id in redo]
        batch = max(i.batch for i in items) + 1
        only = current.scope.endswith(ONLY_RULES)
        plan = _planner(session, ledger).plan(files, _findings(session, files, only), batch)
        # Only what was really looked at again may take the place of an old proposal.
        planned = {f.file_id for f in files if f.facts} - plan.unread.keys()
        planned |= {fid for fid in redo - {f.file_id for f in files} if _gone(session, fid)}
        fresh = {i.id: i for i in plan.items}
        old = []
        for i in items:
            if i.proposal.file_id not in planned or i.resolved or i.outcome == SENT:
                continue
            if i.id in fresh:  # exactly the same change again
                old.append(replace(i, outcome=PENDING, detail="", state=fresh[i.id].state,
                                   edits=fresh[i.id].edits))  # fmt: skip
            else:
                old.append(replace(i, outcome=REPLACED, detail="see the rows below, if any"))
        new = [i for i in plan.items if i.id not in chosen]
        ledger.renew(current.id, old, new)
        items = ledger.items(current.id)
        review.add(session.drive, current, items, [i for i in items if i.batch > 1])
        _say(f"{len(new):,} new proposals in {len(redo):,} files, at the end of the Sheet. "
             "Please decide them")  # fmt: skip
        for line in plan.unread.values():
            _say(f"  not proposed: {line}")
        for fid in redo - planned - plan.unread.keys():
            name = next((i.proposal.name for i in items if i.proposal.file_id == fid), fid)
            _say(f"  not proposed: {name}: it could not be read")
    return 1 if redo - planned else 0


def _gone(session: Session, fid: str) -> bool:
    meta = google.details(session.drive, fid)
    return meta is None or bool(meta.get("trashed"))


# -- preview and apply -----------------------------------------------------------------------


def _open(ledger: Ledger) -> Review:
    current = ledger.review()
    if current is None:
        raise DriveError(NONE_OPEN)
    if current.state == MAKING:
        raise DriveError("The review Sheet is not finished. Run drivenorm review again")
    return current


def _in_reach(session: Session, current: Review) -> None:
    """Outside the person's own My Drive, others may be able to decide in the Sheet."""
    why = review.outside(session.drive, current)
    if why:
        raise DriveError(f"The review Sheet was not read or changed: {why}. {BACK}: {current.link}")


def _same_policy(session: Session, current: Review) -> None:
    if _policy(session) != current.policy:
        raise DriveError(
            "Your rules or your baseline changed since this review was made, so its proposals no "
            "longer follow from them. Give it up with drivenorm review --give-up and start again"
        )


def _half_done(items: Sequence[Item]) -> list[Item]:
    return [i for i in items if i.outcome == SENT]


def _to_do(session: Session, ledger: Ledger, current: Review) -> Choice:
    """The decisions. With other rules or another baseline nothing new is begun, but what an
    interrupted run has begun still has to be finished."""
    items = ledger.items(current.id)
    begun = _half_done(items)
    if not begun or _policy(session) == current.policy:
        _same_policy(session, current)
        return _choice(session, current, items)
    choice = _choice(session, current, items)
    _say("Your rules or your baseline changed since this review was made. Only what an interrupted "
         "run has begun is looked at, and finished if it still follows")  # fmt: skip
    return replace(choice, items=[i for i in choice.items if i.outcome == SENT])


def _choice(session: Session, current: Review, items: Sequence[Item]) -> Choice:
    return _supported(session, choose(current, items, review.read(session.drive, current, items)))


def _supported(session: Session, choice: Choice) -> Choice:
    """An approval rests on what was found, and that rests on the rules and on other files. They
    can have moved or left the Drive since, and so can the file itself, or a folder around it has
    another name. So each approval is judged again by where everything is now, and what does not
    follow any more is not done. What cannot be judged is not done either, but stays approved."""
    asked = choice.approved
    ours = {i.id for i in asked}
    if session.baseline_info() is None or not asked:
        return choice
    ids, places = {i.proposal.file_id for i in asked}, session.store.places()
    files = {f.file_id: _placed(f, places) for f in session.store.files()
             if f.file_id in ids and f.facts and session.store.located(f.file_id)}  # fmt: skip
    read, unread = set[str](), dict[str, str]()

    def look_up(fids: Iterable[str]) -> None:
        for fid in sorted({*fids} - read):
            read.add(fid)
            files.pop(fid, None)
            now = _read_now(session, fid)
            if isinstance(now, FileStatus):
                files[fid] = now
            elif now:
                unread[fid] = now
            # Or else it is gone. Nothing is changed there: apply looks itself, and says why.

    look_up(ids - files.keys())
    baseline, info = session.learned()
    planner = Planner(session.drive, baseline)

    def lapsed() -> dict[str, Item]:
        found = defaultdict(list)
        audit = run_audit("", [*files.values()], baseline, info, max_rows=session.max_rows)
        for f in audit.findings:
            found[f.file_id].append(f)
        return {
            i.id: i for i in asked if (fid := i.proposal.file_id) in files
            and not planner.still_follows(files[fid], found[fid], i.proposal)
        }  # fmt: skip

    off = lapsed()
    if off:  # the last scan can be old, or have read fewer rows. The file itself has the say
        look_up(i.proposal.file_id for i in off.values())
        off = lapsed()
    items, sent = [], dict[str, tuple[str, str]]()
    for i in choice.items:
        p = i.proposal
        if i.id in off or (i.id in ours and p.file_id in unread):
            if p.file_id in unread:  # it is asked again next time
                outcome, why = PENDING, f"{NOT_KNOWN}: {unread[p.file_id]}"
            else:
                there = [*files[p.file_id].folder_ids[:1]] == [p.home]
                outcome, why = STALE, UNSUPPORTED if there else MOVED
            said = f"{p.name}: [{i.id}] is approved, but {why}"
            if i.outcome == SENT:  # it may have arrived, so it has to be looked at first
                sent[i.id] = outcome, why
                if p.file_id in unread or _as_before(p, files[p.file_id]):
                    choice.problems.append(f"{said}. If it has not arrived, it is not sent again")
            else:
                choice.problems.append(said)
                i = replace(i, decision="", outcome=outcome if outcome == STALE else i.outcome,
                            detail=why)  # fmt: skip
        items.append(i)
    return replace(choice, items=items, unsupported=sent)


def _read_now(session: Session, fid: str) -> FileStatus | str | None:
    """A file as it is at this moment, or why that is not known. None: it is not in the
    person's own My Drive any more, and that is certain."""
    try:
        meta = session.drive.get_file(fid)
        session.store.told(meta)
        return status_of(session.drive.read(meta))
    except Unreadable as error:
        return str(error)
    except (DriveError, HttpError) as error:
        why = _about_this_file(error)
    try:
        return why if session.drive.whereabouts(fid) else None
    except (DriveError, HttpError) as error:  # also about a folder around it
        _about_this_file(error)
        return why


def _about_this_file(error: DriveError | HttpError) -> str:
    """What is said of one file. What would keep every other one waiting too ends the run."""
    if isinstance(error, HttpError):
        return f"Google answered {error.resp.status}"
    if isinstance(error, ConnectionLost) or error.for_every_file:
        raise error
    return str(error)


def _as_before(p: Proposal, now: FileStatus) -> bool:
    """Does the file still have what a change that was sent should have put right?"""
    if p.operation == RENAME:
        return now.name == p.now
    if p.operation == MOVE:
        return [*now.folder_ids[:1]] == [p.home]
    if p.operation == CONVERT:
        return True  # the Office file is still there
    return now.facts is not None and p.value in now.facts.counts.get(p.check, ())


def _placed(status: FileStatus, places: Mapping[str, Place]) -> FileStatus:
    """What was read of a file, with the name and the place that it has now."""
    now = places.get(status.file_id)
    if now is None:
        return status
    facts = status.facts and replace(status.facts, name=now.name).at(now)
    return replace(status, name=now.name, path=now.path, folder_ids=tuple(now.folder_ids),
                   facts=facts)  # fmt: skip


def run_preview(session: Session) -> int:
    ledger = session.ledger
    current = _open(ledger)
    if current.state == CLOSING:
        _say("Everything is decided and done. Run drivenorm apply to remove the Sheet")
        return 0
    _in_reach(session, current)
    refresh_scope(session.drive, session.store)
    choice = _to_do(session, ledger, current)
    counts = Counter(SAID_DECISION[i.decision] for i in choice.items if not i.resolved)
    _say("Decisions: " + (", ".join(f"{n:,} {w}" for w, n in sorted(counts.items())) or "all done"))
    _problems(choice)
    waiting, now_at = {i.id for i in choice.waiting()}, session.store.places()
    approved = [i for i in choice.approved if i.id not in {*waiting, *choice.unsupported}]
    if approved:
        _say(f"\ndrivenorm apply would make these {len(approved):,} changes:")
    last = ""
    for i in approved:
        p = i.proposal
        now = now_at.get(p.file_id)
        path = now.path if now else f"{p.folder}/{p.name}".strip("/")
        if path != last:
            _say(f"\n{path}")
            last = path
        places = f" ({p.count:,} places)" if p.count > 1 else ""
        _say(f"  [{i.id}] {p.change}{places}{', ' + p.where if p.where else ''}")
        _say(f"      now:  {p.now}")
        _say(f"      then: {p.then}")
        if p.note:
            _say(f"      note: {p.note}")
    if waiting:
        _say(f"\n{len(waiting):,} approved changes wait for a conversion that is not approved")
    _say("\nNothing was changed. To do exactly this: drivenorm apply --confirm " + choice.code)
    return 0


def _problems(choice: Choice) -> None:
    for line in choice.problems[:SHOWN]:
        _say(f"  ! {line}")
    if len(choice.problems) > SHOWN:
        _say(f"  ! and {len(choice.problems) - SHOWN:,} more")


def run_apply(session: Session, code: str | None) -> int:
    ledger = session.ledger
    with ledger.working():
        current = _open(ledger)
        if current.state == CLOSING:
            return _close(session, ledger, current, [])
        _in_reach(session, current)
        refresh_scope(session.drive, session.store)
        choice = _to_do(session, ledger, current)
        if code != choice.code:
            raise DriveError(
                "Run drivenorm preview first, and then apply with the code it gives"
                if code is None else
                "The decisions are not the ones that this code stands for. Run drivenorm preview "
                "again and look at them"
            )  # fmt: skip
        _problems(choice)
        if choice.approved:  # a missing permission is better found before anything is noted
            _ = session.writer
        planner = _planner(session, ledger)
        applier = Applier(session.drive, lambda: session.writer, ledger, current, planner,
                          session.store.follow)  # fmt: skip
        before = {i.id: i.outcome for i in choice.items}
        try:
            applier.run(choice, lambda i: _still_there(session, planner, i, applier))
        finally:
            _rescan(session, applier)
        items = ledger.items(current.id)
        moved = ""
        try:
            review.show_outcomes(session.drive, current, items)
        except OutOfScope as error:  # meanwhile. What was done is saved, and said here
            moved = str(error)
        _outcomes(items, before)
        _left(session, applier, items)
        if moved:
            _say(f"{moved}. {BACK}")
            return 1
        if all(i.resolved for i in items):
            made = {c.item: c.made for c in ledger.conversions()}
            for i in items:  # there can be a second one that Google was late to list
                for name in applier.clear_copies(i, made[i.id]) if i.id in made else []:
                    _say(f"There is another converted file, '{name}', which someone changed or "
                         "moved. Keep it or move it to the trash yourself")  # fmt: skip
            return _close(session, ledger, current, items)
        open_ = Counter(i.outcome for i in items if not i.resolved)
        _say("The Sheet stays, because this is still open: "
             + ", ".join(f"{n:,} {o}" for o, n in sorted(open_.items())))  # fmt: skip
        if open_.keys() & ANEW:
            _say("To propose what is out of date, failed, not verified or in conflict anew: "
                 "drivenorm review --renew")  # fmt: skip
        return 1


def _outcomes(items: Sequence[Item], before: dict[str, str]) -> None:
    counts = Counter(i.outcome for i in items if before.get(i.id) != i.outcome)
    _say(", ".join(f"{n:,} {o}" for o, n in sorted(counts.items())) or "Nothing new was done")
    for i in items:
        if i.outcome in {*ANEW, SENT} or (i.decision == DONE and not i.resolved):
            _say(f"  [{i.id}] {i.proposal.name}: {i.outcome}: {i.detail}")


def _still_there(session: Session, planner: Planner, item: Item, applier: Applier) -> str:
    """Why something that a person did by hand is not done yet, or ""."""
    p = item.proposal
    became = {c.source: c.made for c in session.ledger.conversions() if c.state == "finished"}
    fid = became.get(p.file_id, p.file_id)
    meta = google.details(session.drive, fid)
    if meta is None or meta.get("trashed"):
        return ""
    if p.operation == RENAME:
        return "the file still has the old name" if meta["name"] == p.now else ""
    if p.check == "duplicate name":
        same = [i for f in meta.get("parents", [])
                for i in google.namesakes(session.drive, f, meta["name"])]  # fmt: skip
        return "there still is another file of this name" if len(same) > 1 else ""
    if p.check in {*SETTABLE, *LISTED} and meta["mimeType"] not in TARGETS and p.where:
        return _spot_left(session, item, meta, applier)
    facts = session.drive.read(session.drive.get_file(fid))
    for f in judge(facts, planner.baseline).findings:
        if f.feature == p.check and (f.value == p.value or p.check == "location"):
            return f"it is still in the file: {f.found}"
    return ""


def _spot_left(session: Session, item: Item, meta: Json, applier: Applier) -> str:
    """Is this very place still as it was? Others with the same value may stay: each is told
    by what is known of it, and the one that nothing accounts for is this one."""
    p = item.proposal

    def look() -> None:
        session.drive.still_mine(meta["id"])

    model = google.load(session.drive, meta, look)
    spots = model.spots(p.check, p.value, p.wanted)
    others = {i.proposal.content for i in applier.items.values()
              if i.id != item.id and i.outcome != REPLACED
              and (i.proposal.file_id, i.proposal.check, i.proposal.value)
              == (p.file_id, p.check, p.value)}  # fmt: skip
    same = Counter(s.content for s in spots)
    for content, n in same.items():
        known = {
            told(content, total, nth) for total in range(n, n + 10) for nth in range(1, total + 1)
        }
        if len(known & others) < n:
            where = next(s.where for s in spots if s.content == content)
            return (f"it is still in the file: {p.value}, {where}. If that is another place, "
                    "choose Reject here, and it is proposed anew next time")  # fmt: skip
    return ""


def _rescan(session: Session, applier: Applier) -> None:
    """Read every changed file again in the normal way. The baseline stays as it was: what
    was not put right must not become normal."""
    for old, new in applier.touched.items():
        try:
            facts = session.drive.read(session.drive.get_file(new))
        except ConnectionLost:
            raise
        except (DriveError, Unreadable) as error:  # it went away since. The next scan sees that
            _say(f"  not checked again: {error}")
            session.store.forget(new)
        else:
            session.store.save(facts, session.max_rows)
        if new != old:
            session.store.forget(old)


def _left(session: Session, applier: Applier, items: Sequence[Item]) -> None:
    """What the normal check now says about the changed files."""
    changed = {new: old for old, new in applier.touched.items()}
    if not changed:
        return
    files = [f for f in session.store.files() if f.file_id in changed]
    left = [f for f in _findings(session, files) if f.level != "info"]
    _say(f"Checked again: {len(files):,} changed files have {len(left):,} differences left")
    others = {(i.proposal.file_id, i.proposal.check, i.proposal.value)
              for i in items if i.outcome != VERIFIED}  # fmt: skip
    for f in left:
        key = (changed[f.file_id], f.feature, f.value)
        done = any((i.proposal.file_id, i.proposal.check, i.proposal.value) == key
                   for i in items if i.outcome == VERIFIED)  # fmt: skip
        if done and key not in others:
            _say(f"  ! {f.name}: the check still finds {f.feature}: {f.found}")


def _close(session: Session, ledger: Ledger, current: Review, items: Sequence[Item]) -> int:
    """Everything is settled and saved. Then, and only then, the Sheet goes."""
    if current.state != CLOSING:
        again = review.read(session.drive, current, items)
        if any(again.decisions.get(i.id) != i.decision for i in items if i.outcome != REPLACED):
            _say("Someone changed a decision in the meantime, so the Sheet stays. Run drivenorm "
                 "preview again")  # fmt: skip
            return 1
        current = ledger.update(current, state=CLOSING)
    left = review.remove(session.drive, current)
    ledger.finish(current)
    if left:
        _say(f"Everything is done. The Sheet was not moved to the trash: {left}. {current.link}")
    else:
        _say("Everything is done. The review Sheet is in the trash of your Drive")
    return 0


# -- rejections and history ------------------------------------------------------------------


def run_rejections(session: Session, allow: Sequence[str], allow_all: bool) -> int:
    ledger = session.ledger
    known = ledger.rejections()
    if allow_all or allow:
        with ledger.working():
            wrong = set(allow) - {r[0] for r in known}
            if wrong:
                raise DriveError(f"No rejection with the ID {', '.join(sorted(wrong))}")
            current = ledger.review()
            still = {i.proposal.rejection for i in ledger.items(current.id)
                     if i.outcome == TURNED_DOWN} if current else set()  # fmt: skip
            if still & (set(allow) or {r[0] for r in known}):
                raise DriveError("This was rejected in the review that is open. Choose something "
                                 "else for it in the Sheet instead")  # fmt: skip
            n = ledger.allow_again(*(r[0] for r in known if allow_all or r[0] in allow))
        _say(f"{n:,} forgotten. They can be proposed again")
        return 0
    if not known:
        _say("You have rejected nothing")
    for fid, when, _, name, said in known:
        _say(f"{fid}  {when[:10]}  {name}: {said}")
    return 0


def run_history(session: Session) -> int:
    ledger = session.ledger
    if not ledger.reviews():
        _say("There was no review yet")
    records = ledger.records()
    for r in ledger.reviews():
        _say(f"\nReview of {r.created[:16].replace('T', ' ')} (UTC), {r.scope}: {r.state}")
        for when, of, item, _file, name, what, outcome in records:
            if of == r.id:
                _say(f"  {when[:16].replace('T', ' ')}  [{item}] {name}: {what}: {outcome}")
    made = ledger.conversions()
    if made:
        _say("\nConverted files (old ID, new ID, state):")
        for c in made:
            _say(f"  {c.source}  {c.made}  {c.state}")
    _say("\nTo take back a change of a Google file, open the file and choose File > Version "
         "history. A converted Office file is in Google's trash for 30 days")  # fmt: skip
    return 0
