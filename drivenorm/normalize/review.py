"""The temporary Google Sheet in which a person decides.

Only two things in it can be filled in: the column Decision of each change and of each
group. Everything else is there to be read. When the decisions are fetched, each row has to
say exactly what the ledger on this computer says. If it does not, the row counts as not
decided. Nothing in the Sheet can say what a change does.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from drivenorm.drive import REPORT_KEY, STATE_KEY, Drive, DriveError
from drivenorm.normalize import google
from drivenorm.normalize.ledger import Review
from drivenorm.normalize.proposal import (
    APPROVED,
    DONE,
    LATER,
    OPERATIONS,
    REJECTED,
    UNDECIDED,
    Group,
    Item,
    groups,
)
from drivenorm.publish import BATCH, UNFINISHED, Rows, create, fill, find, stored, trimmed
from drivenorm.report import CONTROL
from drivenorm.report import exact as stored_exactly

CHANGES, GROUPS, ABOUT = "Changes", "Groups", "About"
COLUMNS = {
    CHANGES: ["Decision", "Outcome", "File", "Folder", "Check", "Change", "Now", "Proposed",
              "Where", "Places", "Operation", "Evidence", "Judged by", "Please note", "Link",
              "Change ID"],
    GROUPS: ["Decision", "Group", "What", "Changes", "Files", "Example", "Group ID"],
}  # fmt: skip
WORDS = {
    "Approved": APPROVED,
    "Rejected": REJECTED,
    "Later": LATER,
    "Done by hand": DONE,
}
SAID = {v: k for k, v in WORDS.items()} | {UNDECIDED: ""}
MEANT = {k.casefold(): v for k, v in WORDS.items()} | {"": UNDECIDED}
HELP = [
    ("What this is", "A form. It proposes changes to files in your Drive. Nothing is changed "
     "when you fill it in: that takes the command drivenorm apply on your computer."),
    ("Approved", "Make exactly this change."),
    ("Rejected", "Leave it as it is, and do not propose it again as long as nothing changes."),
    ("Later", "Not now. It stays open, also when its group is approved."),
    ("Done by hand", "You changed it yourself. It is checked."),
    ("Left empty", "Not decided. An empty cell is never an approval."),
    ("Groups", "The tab Groups decides all changes of one kind, or of one file, at once. A "
     "decision in the tab Changes comes before that of a group."),
    ("By hand", "Rows with this operation cannot be done by a program. Change the file yourself "
     "and choose Done by hand, or choose Rejected to keep it."),
    ("Other columns", "Please leave them as they are. A row that was changed is not used. You can "
     "sort and filter."),
    ("Next", "drivenorm preview shows what would happen. drivenorm apply does it."),
    ("Afterwards", "When every row is applied and checked, rejected or done by hand, this Sheet "
     "goes to the trash by itself."),
]  # fmt: skip


@dataclass
class Answers:
    decisions: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


HIDING = re.compile("[\u200b-\u200c\u2060\ufeff\u00ad]")


def exact(text: str) -> str:
    """Also marks that turn the reading order around or cannot be seen are shown."""
    for pattern in (CONTROL, HIDING):
        text = pattern.sub(lambda m: f"\\u{ord(m[0]):04x}", text)
    return stored_exactly(text)


def _row(item: Item) -> list[str]:
    p = item.proposal
    outcome = f"{item.outcome}: {item.detail}" if item.detail else item.outcome
    row = [SAID[item.decision], outcome, p.name, p.folder, p.check, p.change, p.now, p.then,
           p.where, f"{p.count:,}", OPERATIONS[p.operation], p.why, p.basis, p.note, p.url,
           item.id]  # fmt: skip
    return [exact(v) for v in row]


def _group_row(g: Group) -> list[str]:
    what = "all changes of this kind" if g.kind == "change" else "all changes of this file"
    row = ["", g.label, what, f"{len(g.members):,}", f"{g.files:,}", g.example[:500], g.group_id]
    return [exact(v) for v in row]


def _tabs(review: Review, items: Sequence[Item]) -> dict[str, Rows]:
    about = [["About", ""], *map(list, HELP), ["Made", review.created], ["Files", review.scope],
             ["Review ID", review.id]]  # fmt: skip
    return {
        CHANGES: [COLUMNS[CHANGES], *map(_row, items)],
        GROUPS: [COLUMNS[GROUPS], *map(_group_row, groups(list(items)))],
        ABOUT: about,
    }


def write(drive: Drive, review: Review, items: Sequence[Item], font: str) -> tuple[str, str]:
    """Make the Sheet, or finish it after an interruption. Returns its ID and its link."""
    found = find(drive, review.id)
    found.sort(key=lambda f: f["properties"].get(STATE_KEY) != "complete")
    sheet = found[0] if found else create(drive, review.id, UNFINISHED + review.title, set())
    fid = str(sheet["id"])
    if sheet["properties"].get(STATE_KEY) == "complete":
        return fid, str(sheet["webViewLink"])  # someone may have started to decide in it
    fill(drive, fid, _tabs(review, items), font)
    _guide(drive, fid)
    body = {"name": review.title, "properties": {STATE_KEY: "complete"}}
    drive.execute(drive.drive.files().update(fileId=fid, body=body, fields="id"))
    return fid, str(sheet["webViewLink"])


def _change(drive: Drive, fid: str, requests: list[dict[str, Any]]) -> None:
    api = drive.sheets.spreadsheets()
    drive.execute(api.batchUpdate(spreadsheetId=fid, body={"requests": requests}))


def _book(drive: Drive, fid: str) -> dict[str, dict[str, Any]]:
    fields = "sheets(properties(sheetId,title,gridProperties(rowCount)),protectedRanges(range))"
    answer = drive.execute(drive.sheets.spreadsheets().get(spreadsheetId=fid, fields=fields))
    return {s["properties"]["title"]: s for s in answer["sheets"]}


def _guide(drive: Drive, fid: str) -> None:
    """Choices for the decisions, and a warning before anything else is changed."""
    requests: list[dict[str, Any]] = []
    choices = {
        "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": w} for w in WORDS]},
        "strict": True,
        "showCustomUi": True,
    }
    for title, sheet in _book(drive, fid).items():
        tab = {"sheetId": sheet["properties"]["sheetId"]}
        decisions = tab | {"startRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 1}
        if title in COLUMNS:
            requests.append({"setDataValidation": {"range": decisions, "rule": choices}})
        if not sheet.get("protectedRanges"):
            free = {"unprotectedRanges": [decisions]} if title in COLUMNS else {}
            requests.append({"addProtectedRange": {"protectedRange": {
                "range": tab, "warningOnly": True, "description": "Only decisions are used",
                **free}}})  # fmt: skip
    _change(drive, fid, requests)


def read(drive: Drive, review: Review, items: Sequence[Item]) -> Answers:
    """What the person decided, for each change whose row is still what was written."""
    answers = Answers()
    held = {t: _held(drive, review, t) for t in COLUMNS}
    own, problems = _chosen(held[CHANGES], {i.id: _row(i) for i in items}, {0, 1}, "change")
    all_groups = groups(list(items))
    by_group, more = _chosen(held[GROUPS], {g.group_id: _group_row(g) for g in all_groups}, {0},
                             "group")  # fmt: skip
    answers.problems = problems + more
    chosen: defaultdict[str, set[str]] = defaultdict(set)
    for g in all_groups:
        if by_group.get(g.group_id):
            for member in g.members:
                chosen[member].add(by_group[g.group_id])
    for item in items:
        if item.id not in own:
            answers.decisions[item.id] = UNDECIDED  # its row is gone or was changed
            continue
        decision, told = own[item.id], chosen.get(item.id, set())
        if not decision and len(told) == 1:
            (decision,) = told
        elif not decision and told:
            answers.problems.append(
                f"{item.proposal.name}: its groups were decided in different ways, so decide "
                f"this change itself ({item.id})"
            )
        if decision == APPROVED and not item.proposal.automatic:
            answers.problems.append(
                f"{item.proposal.name}: '{item.proposal.check}' cannot be done by a program. "
                f"Choose Done by hand or Rejected ({item.id})"
            )
            decision = UNDECIDED
        answers.decisions[item.id] = decision
    return answers


def _held(drive: Drive, review: Review, title: str) -> Rows:
    rows = stored(drive, review.sheet_id, title)
    if rows is None or not rows or trimmed(rows)[:1] != [COLUMNS[title]]:
        raise DriveError(
            f"The tab '{title}' of the review Sheet is missing or its columns were changed, so "
            f"nothing was read from it. Undo that in the Sheet: {review.link}"
        )
    width = len(COLUMNS[title])
    return [r + [""] * (width - len(r)) for r in rows[1:] if any(r)]


def _chosen(rows: Rows, written: dict[str, list[str]], free: set[int], what: str
            ) -> tuple[dict[str, str], list[str]]:  # fmt: skip
    """The decision in each row that is still as it was written, by ID."""
    found: dict[str, str] = {}
    bad: dict[str, str] = {}
    for row in rows:
        fid = row[-1]
        if fid not in written:
            bad.setdefault(fid or "a row without an ID", f"is no {what} of this review")
            continue
        same = all(a == b for n, (a, b) in enumerate(zip(row, written[fid], strict=False))
                   if n not in free) and len(row) == len(written[fid])  # fmt: skip
        decision = MEANT.get(row[0].strip().casefold())
        if not same:
            bad[fid] = "was changed in another column than Decision"
        elif decision is None:
            bad[fid] = f"has a decision that is not one of the choices: '{row[0][:40]}'"
        elif found.setdefault(fid, decision) != decision:
            bad[fid] = "is there twice, with different decisions"
    for fid in written.keys() - found.keys() - bad.keys():
        bad[fid] = "is no longer in the Sheet"
    return (
        {fid: d for fid, d in found.items() if fid not in bad},
        [f"The row of {what} {fid} {why}. It counts as not decided"
         for fid, why in sorted(bad.items())],
    )  # fmt: skip


def show_outcomes(drive: Drive, review: Review, items: Sequence[Item]) -> None:
    """Write the column Outcome. Rows may have been sorted, so each is looked up first."""
    outcomes = {i.id: _row(i)[1] for i in items}
    rows = stored(drive, review.sheet_id, CHANGES) or []
    width = len(COLUMNS[CHANGES])
    column = [[outcomes.get(r[-1], r[1]) if len(r) == width else [*r, "", ""][1]]
              for r in rows[1:]]  # fmt: skip
    if column:
        drive.execute(
            drive.sheets.spreadsheets().values().update(
                spreadsheetId=review.sheet_id, range=f"'{CHANGES}'!B2", valueInputOption="RAW",
                body={"values": column},
            )
        )  # fmt: skip


def add(drive: Drive, review: Review, items: Sequence[Item], new: Sequence[Item]) -> None:
    """Newer proposals go below the others, so that decisions stay where they are. Rows
    that are there already, after an interruption, are not written again."""
    fresh = groups(list(new))
    todo = {CHANGES: [_row(i) for i in new], GROUPS: [_group_row(g) for g in fresh]}
    for title, rows in todo.items():
        held = stored(drive, review.sheet_id, title) or []
        there = {r[-1] for r in held if r}
        rows = [r for r in rows if r[-1] not in there]
        if not rows:
            continue
        tab = _book(drive, review.sheet_id)[title]["properties"]
        size = {"rowCount": max(len(held) + len(rows), 2)}
        _change(drive, review.sheet_id, [{"updateSheetProperties": {
            "properties": {"sheetId": tab["sheetId"], "gridProperties": size},
            "fields": "gridProperties.rowCount"}}])  # fmt: skip
        for start in range(0, len(rows), BATCH):
            drive.execute(
                drive.sheets.spreadsheets().values().update(
                    spreadsheetId=review.sheet_id, range=f"'{title}'!A{len(held) + start + 1}",
                    valueInputOption="RAW", body={"values": rows[start : start + BATCH]},
                )
            )  # fmt: skip
        after = {r[-1] for r in stored(drive, review.sheet_id, title) or [] if r}
        if not {r[-1] for r in rows} <= after:
            raise DriveError("The new rows did not all arrive. Run drivenorm review --renew again")
    _guide(drive, review.sheet_id)
    show_outcomes(drive, review, items)


def remove(drive: Drive, review: Review, unfinished: bool = False) -> str:
    """Move the Sheet to the trash, if it is certain that it is this review and nothing
    else. Returns why it was left, or ""."""
    meta = google.details(drive, review.sheet_id)
    if meta is None or meta.get("trashed"):
        return ""  # it is gone already
    if not meta.get("ownedByMe") or meta.get("properties", {}).get(REPORT_KEY) != review.id:
        return "the file with its ID is not the Sheet that this review made"
    if not unfinished and set(_book(drive, review.sheet_id)) != {*COLUMNS, ABOUT}:
        return "someone added or removed a tab, so it may hold something of yours"
    google.trash(drive, review.sheet_id)
    after = google.details(drive, review.sheet_id)
    if after is not None and not after.get("trashed"):
        return "Google did not move it to the trash"
    return ""


def abandon(drive: Drive, review: Review) -> str:
    """Remove a Sheet that was never finished, so nobody has decided anything in it."""
    for sheet in find(drive, review.id):
        left = remove(drive, replace(review, sheet_id=str(sheet["id"])), unfinished=True)
        if left:
            return left
    return ""


def decided(items: Sequence[Item], answers: Answers) -> list[Item]:
    return [replace(i, decision=answers.decisions.get(i.id, UNDECIDED)) for i in items]
