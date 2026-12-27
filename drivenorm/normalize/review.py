"""The temporary Google Sheet in which a person decides.

It shows two tabs. FINDINGS has one row for each place with something to decide, FILES one row
for each file. Only the column Decision can be filled in. Everything else is there to be read.
When the decisions are fetched, each row has to say exactly what the ledger on this computer
says. If it does not, the row counts as not decided. Nothing in the Sheet can say what a change
does. A hidden column holds the ID of each row, and a hidden tab what the review is about.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from drivenorm.compare import LEARNED
from drivenorm.drive import REPORT_KEY, STATE_KEY, Drive, DriveError
from drivenorm.normalize import google
from drivenorm.normalize.ledger import Review
from drivenorm.normalize.models import digest, rgb, starts
from drivenorm.normalize.proposal import (
    APPROVED,
    BY_HAND,
    CONFLICT,
    CONVERT,
    DONE,
    FAILED,
    LATER,
    MANUAL,
    MOVE,
    PENDING,
    REJECTED,
    RENAME,
    REPLACED,
    SENT,
    STALE,
    TURNED_DOWN,
    UNDECIDED,
    UNSURE,
    VERIFIED,
    Item,
    Proposal,
)
from drivenorm.publish import UNFINISHED, Rows, create, fill, find, stored, trimmed
from drivenorm.report import CONTROL
from drivenorm.report import exact as stored_exactly

FINDINGS, FILES, ABOUT = "FINDINGS", "FILES", "About"
COLUMNS = {
    FINDINGS: ["File", "Issue", "Location", "Why flagged", "Proposed fix", "Decision", "ID"],
    FILES: ["File", "Findings", "Unresolved", "File decision", "ID"],
}
FIX, DECISION = 4, {FINDINGS: 5, FILES: 3}  # which columns these are
WIDTHS = {FINDINGS: (190, 220, 210, 270, 420, 130), FILES: (320, 90, 100, 160)}
WORDS = {
    "Pending": UNDECIDED,
    "Approve": APPROVED,
    "Reject": REJECTED,
    "Manual review": LATER,
    "Done manually": DONE,
}
FILE_WORDS = {"Pending": UNDECIDED, "Approve remaining": APPROVED, "Reject remaining": REJECTED}
SAID = {v: k for k, v in WORDS.items()}
STATUS = {
    VERIFIED: "Applied and verified",
    TURNED_DOWN: "Rejected, left as it is",
    BY_HAND: "Done manually and verified",
    REPLACED: "Replaced by a newer row",
    SENT: "Sent, NOT VERIFIED yet",
    UNSURE: "NOT VERIFIED",
    FAILED: "Not applied",
    STALE: "Out of date, not applied",
    CONFLICT: "Conflict, not applied",
}
SETTLED = (VERIFIED, TURNED_DOWN, BY_HAND, REPLACED)
# A decision for a whole file does not approve these: each needs a look of its own.
OWN_LOOK = frozenset({"unused grid", "yes/no text"})
HELP = [
    ("What this is", "A form. It proposes changes to files in your Drive. Nothing is changed "
     "when you fill it in: that takes the command drivenorm apply on your computer."),
    ("Pending", "Not decided. It is never taken for an approval."),
    ("Approve", "Make exactly this change."),
    ("Reject", "Leave it as it is, and do not propose it again as long as nothing changes. Once "
     "that is carried out, only Approve, Manual review or Done manually takes it back."),
    ("Manual review", "Not now. It stays open, whatever is decided for the file."),
    ("Done manually", "You changed it yourself. It is checked."),
    ("The tab FILES", "Approve remaining and Reject remaining are for every row of the file that "
     "is still Pending. A decision in FINDINGS comes first. Approve remaining leaves out what "
     "needs a look of its own: turning an Office file into a Google file, deleting empty rows "
     "and columns, making checkboxes, and what only you can do."),
    ("Status", "After drivenorm apply, a fix starts with [Applied and verified], or with the "
     "reason why it is still open. A row that says Approve without that is not applied yet. The "
     "column Decision is yours: the program never writes in it. So a row that was decided in "
     "FILES still says Pending there."),
    ("Other columns", "Please leave them as they are. A row that was changed is not used. You can "
     "sort and filter."),
    ("Next", "drivenorm preview shows what would happen. drivenorm apply does it."),
    ("Afterwards", "When every row is applied and checked, rejected or done manually, this Sheet "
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


# -- what a row says ----------------------------------------------------------------------

ISSUES = {
    "dash": "{} in the text",
    "quotes": "{} quotation marks",
    "arrow": "Arrow: {}",
    "hidden character": "Character that can't be seen: {}",
    "box symbol": "Box symbol {}",
    "placeholder": "Tag for something unfinished: {}",
    "font": "Font: {}",
    "font of empty cells": "Font of empty cells: {}",
    "body text size": "Text size: {}",
    "text size": "Text size: {}",
    "line spacing": "Line spacing: {}",
    "bullet": "Bullet symbol, {}",
    "typed bullet": "Bullet typed by hand: {}",
    "row height": "Row height: {}",
    "tab name": "Name of the document tab: {}",
    "several tab names": "Name of a document tab: {}",
    "long heading": "Very long heading",
    "heading without text": "Heading without words: {}",
    "separator": "Dividing line that is no real one: {}",
    "unresolved color": "Color that is not defined: {}",
    "link without underline": "Link without an underline",
    "yes/no text": "Column that could be checkboxes: {}",
    "error cell": "Error in a cell: {}",
    "narrow column": "Column narrower than its heading",
    "unused grid": "{} after the data",
    "import note": "Note left by an Excel import",
    "import comment": "Comment left by an Excel import",
    "file format": "{} file among Google files",
    "location": "In another folder than expected",
    "duplicate name": "Another file here has the same name",
}


def issue(p: Proposal) -> str:
    if p.operation == RENAME:
        return f"File name: {p.value}"
    said = ISSUES.get(p.check, f"{p.check}: {{}}".replace("name ", "file name, ", 1)
                      if p.check.startswith("name ") else f"{p.check}: {{}}")  # fmt: skip
    said = said.format(p.value)
    return said[:1].upper() + said[1:]


def place(p: Proposal) -> str:
    """Where it is, with the first words, because not every place can have a link."""
    if not p.where:
        return {RENAME: "File name", MOVE: "Folder"}.get(p.operation, "Whole file")
    words = "" if "“" in p.where or p.check in OWN_LOOK else starts(p.now)
    return f"{p.where[:1].upper()}{p.where[1:]}{words}"


def reason(p: Proposal) -> str:
    return f"Unusual here, which does not make it wrong: {p.why}" if p.basis == LEARNED else p.why


def fix(p: Proposal) -> str:
    """Exactly what is there and what would be. This is what an approval is about."""
    if p.operation == MANUAL:
        lines = [f"Now: {exact(p.now)}", f"By hand: {exact(p.note)}"]
        if p.wanted:
            lines.insert(1, f"Should be: {exact(p.wanted)}")
        return "\n".join(lines)
    now, then = exact(p.now), exact(p.then)
    if p.operation == CONVERT:
        now, then = f"{now} ({p.format})", f"{then} (Google file). The {p.format} file goes to "
        then += "the trash"
    note = [f"Note: {exact(p.note)}"] if p.note else []
    return "\n".join([f"Before: {now}", f"After: {then}", *note])


def status(item: Item) -> str:
    """What became of it, in front of the fix. "" as long as there is nothing to say."""
    said = STATUS.get(item.outcome, "")
    if item.outcome == PENDING:
        said = "Approved, not applied" if item.decision == APPROVED else "Open"
        said = said if item.detail or item.decision == APPROVED else ""
    detail = " ".join(exact(item.detail).split())
    return f"[{said}{': ' if detail else ''}{detail}]\n" if said else ""


_STATUS = re.compile(r"\A\[[^\n]*\]\n")


def link(p: Proposal) -> str:
    """Opens the file, at the place itself if Google has a link for that."""
    kinds = {"Google Doc": "document", "Google Sheet": "spreadsheets",
             "Google Slides": "presentation"}  # fmt: skip
    if not p.anchor or p.format not in kinds:
        return p.url
    return f"https://docs.google.com/{kinds[p.format]}/d/{p.file_id}/edit{p.anchor}"


def _labels(items: Sequence[Item]) -> dict[str, str]:
    """The name of each file, with its folder if another file here has the same name. Rows that
    are added later do not change what the earlier ones say."""
    seen: defaultdict[str, set[str]] = defaultdict(set)
    alike: defaultdict[str, list[str]] = defaultdict(list)  # also the folder is the same
    said = {}
    for batch in sorted({i.batch for i in items}):
        now = [i for i in items if i.batch == batch]
        for i in now:
            seen[i.proposal.name].add(i.proposal.file_id)
        for i in now:
            p = i.proposal
            folder = p.folder or "top of the Drive"
            if p.file_id not in alike[f"{p.name} (in {folder})"]:
                alike[f"{p.name} (in {folder})"].append(p.file_id)
        for i in now:
            p = i.proposal
            full = f"{p.name} (in {p.folder or 'top of the Drive'})"
            if len(alike[full]) > 1:
                full = f"{full[:-1]}, file {alike[full].index(p.file_id) + 1})"
            said[i.id] = exact(full if len(seen[p.name]) > 1 else p.name)
    return said


def finding_rows(items: Sequence[Item]) -> dict[str, list[str]]:
    """The row of each item, by ID, as it was written: undecided and without a status."""

    def kind(i: Item) -> tuple[object, ...]:
        p = i.proposal
        return i.batch, p.file_id, p.check, p.value, p.operation == RENAME

    labels, total, seen = _labels(items), Counter(map(kind, items)), Counter[tuple[object, ...]]()
    rows = {}
    for i in items:
        p, same = i.proposal, kind(i)
        seen[same] += 1
        many = f" ({seen[same]:,} of {total[same]:,} in this file)" if total[same] > 1 else ""
        rows[i.id] = [labels[i.id], exact(issue(p)) + many, exact(place(p)), exact(reason(p)),
                      fix(p), SAID[UNDECIDED], i.id]  # fmt: skip
    return rows


@dataclass
class FileRow:
    label: str
    url: str
    findings: int
    unresolved: int
    id: str

    @property
    def cells(self) -> list[Any]:
        """The counts are numbers, so that they are sorted as such."""
        return [self.label, self.findings, self.unresolved, SAID[UNDECIDED], self.id]


def file_rows(items: Sequence[Item]) -> dict[str, FileRow]:
    """By the ID of the file. The ID of the row is another one after new proposals for the
    file, so a decision that was made before them is not used for them."""
    labels = _labels(items)
    by_file: defaultdict[str, list[Item]] = defaultdict(list)
    for i in items:
        by_file[i.proposal.file_id].append(i)
    return {
        fid: FileRow(labels[mine[-1].id], mine[-1].proposal.url,
                     sum(i.outcome != REPLACED for i in mine),
                     sum(not i.resolved for i in mine),
                     f"{digest(fid)[:10]}-{max(i.batch for i in mine)}")
        for fid, mine in by_file.items()
    }  # fmt: skip


# -- making the Sheet ---------------------------------------------------------------------


def _tabs(review: Review, items: Sequence[Item]) -> dict[str, Rows]:
    about = [["About", ""], *map(list, HELP), ["Made", review.created], ["Files", review.scope],
             ["Review ID", review.id]]  # fmt: skip
    return {
        FINDINGS: [COLUMNS[FINDINGS], *finding_rows(items).values()],
        FILES: [COLUMNS[FILES], *(f.cells for f in file_rows(items).values())],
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
    _dress(drive, fid, items)
    body = {"name": review.title, "properties": {STATE_KEY: "complete"}}
    drive.execute(drive.drive.files().update(fileId=fid, body=body, fields="id"))
    return fid, str(sheet["webViewLink"])


BATCH = 500  # rows or requests at a time


def _change(drive: Drive, fid: str, requests: Sequence[dict[str, Any]]) -> None:
    api = drive.sheets.spreadsheets()
    for start in range(0, len(requests), BATCH):
        body = {"requests": requests[start : start + BATCH]}
        drive.execute(api.batchUpdate(spreadsheetId=fid, body=body))


def _book(drive: Drive, fid: str) -> dict[str, dict[str, Any]]:
    fields = (
        "sheets(properties(sheetId,title,gridProperties(rowCount)),protectedRanges(range),"
        "conditionalFormats(ranges),basicFilter)"
    )
    answer = drive.execute(drive.sheets.spreadsheets().get(spreadsheetId=fid, fields=fields))
    return {s["properties"]["title"]: s for s in answer["sheets"]}


def _starts(area: dict[str, Any], kind: str, value: str, **look: str) -> dict[str, Any]:
    """Another look for cells that say this. No formula, because those depend on the language
    of the Sheet."""
    style: dict[str, Any] = {}
    if "back" in look:
        style["backgroundColorStyle"] = rgb(look["back"])
    if "text" in look:
        style["textFormat"] = {"foregroundColorStyle": rgb(look["text"])}
    condition = {"type": kind, "values": [{"userEnteredValue": value}]}
    rule = {"ranges": [area], "booleanRule": {"condition": condition, "format": style}}
    return {"addConditionalFormatRule": {"rule": rule, "index": 0}}


GRAY, YELLOW, GREEN, RED = "#5f6368", "#fce8b2", "#b7e1cd", "#f4c7c3"


def _guide(drive: Drive, fid: str) -> None:
    """How the tabs look, and a warning before anything but a decision is changed."""
    requests: list[dict[str, Any]] = []
    book = _book(drive, fid)
    for title, columns in COLUMNS.items():
        sheet = book[title]
        tab = {"sheetId": sheet["properties"]["sheetId"]}
        decision = DECISION[title]
        body = tab | {"startRowIndex": 1}

        def column(n: int, area: dict[str, Any] = body) -> dict[str, Any]:
            return area | {"startColumnIndex": n, "endColumnIndex": n + 1}

        requests.append({"repeatCell": {
            "range": tab | {"startRowIndex": 0, "endRowIndex": 1},
            "cell": {"userEnteredFormat": {"backgroundColorStyle": rgb("#f3f3f3")}},
            "fields": "userEnteredFormat.backgroundColorStyle"}})  # fmt: skip
        chosen = ("The tab FILES",) if title == FILES else tuple(WORDS)
        note = "\n".join(f"{word}: {said}" for word, said in HELP if word in (*chosen, "Next"))
        requests.append({"updateCells": {
            "start": tab | {"rowIndex": 0, "columnIndex": decision},
            "rows": [{"values": [{"note": note}]}], "fields": "note"}})  # fmt: skip
        sizes = [({"pixelSize": w}, "pixelSize") for w in WIDTHS[title]]
        for n, (size, what) in enumerate([*sizes, ({"hiddenByUser": True}, "hiddenByUser")]):
            requests.append({"updateDimensionProperties": {
                "range": tab | {"dimension": "COLUMNS", "startIndex": n, "endIndex": n + 1},
                "properties": size, "fields": what}})  # fmt: skip
        if not sheet.get("conditionalFormats"):
            if title == FINDINGS:
                for outcome, word in STATUS.items():
                    look = {"text": GRAY} if outcome in SETTLED else {"back": YELLOW}
                    requests.append(_starts(column(FIX), "TEXT_STARTS_WITH", f"[{word}", **look))
                requests.append(_starts(column(decision), "TEXT_EQ", "Approve", back=GREEN))
                requests.append(_starts(column(decision), "TEXT_EQ", "Reject", back=RED))
            else:
                requests.append(_starts(column(2), "NUMBER_EQ", "0", text=GRAY))
        if not sheet.get("protectedRanges"):
            requests.append({"addProtectedRange": {"protectedRange": {
                "range": tab, "warningOnly": True, "description": "Only decisions are used",
                "unprotectedRanges": [column(decision)]}}})  # fmt: skip
        assert len(columns) == len(WIDTHS[title]) + 1
    about = {"sheetId": book[ABOUT]["properties"]["sheetId"], "hidden": True}
    requests.append({"updateSheetProperties": {"properties": about, "fields": "hidden"}})
    _change(drive, fid, requests)


def _choices(words: Iterable[str]) -> dict[str, Any]:
    values = [{"userEnteredValue": w} for w in words]
    return {"condition": {"type": "ONE_OF_LIST", "values": values}, "strict": True,
            "showCustomUi": True}  # fmt: skip


def _linked(url: str) -> dict[str, Any]:
    return {"userEnteredFormat": {"textFormat": {"link": {"uri": url}}}} if url else {}


def _dress(drive: Drive, fid: str, items: Sequence[Item], again: int = 2) -> None:
    """The look, links and choices of every row. Each row is looked up by its ID, and doing it
    twice gives the same, so an interruption leaves nothing behind."""
    book = _book(drive, fid)
    looks: dict[str, list[dict[str, Any]]] = {}
    for i in items:
        p = i.proposal
        words = [w for w in WORDS if p.automatic or w != "Approve"]
        looks[i.id] = [_linked(p.url), {}, _linked(link(p)), {}, {},
                       {"dataValidation": _choices(words)}, {}]  # fmt: skip
    for f in file_rows(items).values():
        looks[f.id] = [_linked(f.url), {}, {}, {"dataValidation": _choices(FILE_WORDS)}, {}]
    whole = {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}
    for title in COLUMNS:
        tab = {"sheetId": book[title]["properties"]["sheetId"]}
        rows = stored(drive, fid, title) or []
        requests: list[dict[str, Any]] = [{"repeatCell": {
            "range": tab, "cell": {"userEnteredFormat": whole},
            "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"}}]  # fmt: skip
        for n, row in enumerate(rows):
            if row and row[-1] in looks:
                requests.append({"updateCells": {
                    "start": tab | {"rowIndex": n, "columnIndex": 0},
                    "rows": [{"values": looks[row[-1]]}],
                    "fields": "userEnteredFormat.textFormat.link,dataValidation"}})  # fmt: skip
        _change(drive, fid, requests)
        if again and [r[-1:] for r in stored(drive, fid, title) or []] != [r[-1:] for r in rows]:
            _dress(drive, fid, items, again - 1)  # sorted in the meantime


# -- reading the decisions ----------------------------------------------------------------


def _settled(item: Item) -> bool:
    return item.outcome == SENT or (item.resolved and item.outcome != TURNED_DOWN)


def read(drive: Drive, review: Review, items: Sequence[Item]) -> Answers:
    """What the person decided, for each change whose row is still what was written."""
    answers = Answers()

    def same(row: list[str], written: list[str]) -> bool:
        bare = [*row[:FIX], _STATUS.sub("", row[FIX]), *row[FIX + 1 :]]
        return bare[: FIX + 1] == written[: FIX + 1] and bare[-1] == written[-1]

    done = {i.id for i in items if i.resolved}
    own, problems = _chosen(
        _held(drive, review, FINDINGS), finding_rows(items), FINDINGS, WORDS, same, done
    )
    files = file_rows(items)
    done = {f.id for f in files.values() if not f.unresolved}
    whole, more = _chosen(
        _held(drive, review, FILES), {f.id: f.cells for f in files.values()}, FILES, FILE_WORDS,
        lambda row, written: row[0] == written[0], done,
    )  # fmt: skip
    answers.problems = problems + more
    left: Counter[str] = Counter()
    for item in items:
        p = item.proposal
        decision = own.get(item.id, UNDECIDED)
        if decision == UNDECIDED and (_settled(item) or item.resolved):
            # What is done stays done, whatever became of its row. That goes for a rejection
            # too, so "remaining" does not take it back. Only a decision in its own row does.
            answers.decisions[item.id] = item.decision
            continue
        if item.id not in own:
            answers.decisions[item.id] = UNDECIDED  # its row is gone or was changed
            continue
        if decision == UNDECIDED:
            decision = whole.get(files[p.file_id].id, UNDECIDED)
            if decision == APPROVED and (
                not p.automatic or p.operation == CONVERT or p.check in OWN_LOOK
            ):
                decision = UNDECIDED
                left[p.name] += 1
        if decision == APPROVED and not p.automatic:
            answers.problems.append(
                f"{p.name}: '{p.check}' cannot be done by a program. "
                f"Choose Done manually or Reject ({item.id})"
            )
            decision = UNDECIDED
        answers.decisions[item.id] = decision
    answers.problems += [
        f"{name}: Approve remaining leaves {n:,} of its rows for you to decide in {FINDINGS}"
        for name, n in left.items()
    ]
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


def _chosen(rows: Rows, written: dict[str, list[str]], title: str, words: dict[str, str],
            same: Callable[[list[str], list[str]], bool], done: set[str],
            ) -> tuple[dict[str, str], list[str]]:  # fmt: skip
    """The decision in each row that is still as it was written, by ID. Of what is done
    nothing is asked any more, so its rows are no problem."""
    what = "finding" if title == FINDINGS else "file"
    meant = {k.casefold(): v for k, v in words.items()} | {"": UNDECIDED}
    found: dict[str, str] = {}
    bad: dict[str, str] = {}
    for row in rows:
        rid = row[len(COLUMNS[title]) - 1]
        if rid not in written:
            bad.setdefault(rid or "without an ID", f"is no {what} of this review")
            continue
        said = row[DECISION[title]].strip()
        decision = meant.get(said.casefold())
        if len(row) != len(written[rid]) or not same(row, written[rid]):
            bad[rid] = "was changed in another column than Decision"
        elif decision is None:
            bad[rid] = f"has a decision that is not one of the choices: '{said[:40]}'"
        elif found.setdefault(rid, decision) != decision:
            bad[rid] = "is there twice, with different decisions"
    for rid in written.keys() - found.keys() - bad.keys():
        bad[rid] = "is no longer in the Sheet"
    said_of = {rid: f" ({cells[0][:60]})" for rid, cells in written.items()}
    return (
        {rid: d for rid, d in found.items() if rid not in bad},
        [f"The row of {what} {rid}{said_of.get(rid, '')} {why}. It counts as not decided"
         for rid, why in sorted(bad.items()) if rid not in done],
    )  # fmt: skip


# -- keeping it up to date ----------------------------------------------------------------


def _put(tab: int, row: int, column: int, value: str | int) -> dict[str, Any]:
    kind = "numberValue" if isinstance(value, int) else "stringValue"
    return {"updateCells": {
        "start": {"sheetId": tab, "rowIndex": row, "columnIndex": column},
        "rows": [{"values": [{"userEnteredValue": {kind: value}}]}],
        "fields": "userEnteredValue"}}  # fmt: skip


def show_outcomes(drive: Drive, review: Review, items: Sequence[Item]) -> None:
    """Write what became of each change, and count again. The rows can be sorted at any moment,
    also between looking and writing. So a decision is never written, and afterwards all rows
    are read again. If a text went to the wrong row, that row gets its own one back. A text
    that a person changed is left, and its row does not count."""
    written, known = finding_rows(items), {i.id: i for i in items}
    files = {f.id: f for f in file_rows(items).values()}
    tabs = {t: s["properties"]["sheetId"] for t, s in _book(drive, review.sheet_id).items()}
    # Nobody types a status. So a row with that of another row got it from here, maybe from a
    # run that was interrupted.
    plains = {w[FIX] for w in written.values()}
    sent: set[str] = set()
    edited: set[str] = set()
    for again in range(4):
        todo = []
        for n, row in enumerate(stored(drive, review.sheet_id, FINDINGS) or []):
            if len(row) != len(COLUMNS[FINDINGS]) or row[-1] not in known:
                continue
            item, plain = known[row[-1]], written[row[-1]][FIX]
            now = status(item) + plain
            bare = _STATUS.sub("", row[FIX])
            own = bare == plain
            strayed = bare != row[FIX] and bare in plains
            if not own and not strayed and not again:
                edited.add(item.id)
            ours = own or strayed or row[FIX] in sent
            if row[FIX] != now and ours and item.id not in edited:
                todo.append(_put(tabs[FINDINGS], n, FIX, now))
        for n, row in enumerate(stored(drive, review.sheet_id, FILES) or []):
            f = files.get(row[-1]) if row else None
            for column, count in ((1, f.findings), (2, f.unresolved)) if f else ():
                if row[column] != str(count):
                    todo.append(_put(tabs[FILES], n, column, count))
        if not todo or again == 3:
            return
        sent |= {status(i) + written[i.id][FIX] for i in items}
        _change(drive, review.sheet_id, todo)


def add(drive: Drive, review: Review, items: Sequence[Item], new: Sequence[Item]) -> None:
    """Newer proposals go below the others, so that decisions stay where they are. Rows
    that are there already, after an interruption, are not written again."""
    show_outcomes(drive, review, items)
    tabs = {t: s["properties"]["sheetId"] for t, s in _book(drive, review.sheet_id).items()}
    # A file with new proposals is asked about again. If the rows are sorted while they are
    # written, a line can go to the wrong place, so look again until all are right.
    for _ in range(4):
        held = {t: stored(drive, review.sheet_id, t) or [] for t in COLUMNS}
        at = {r[-1].partition("-")[0]: (n, r[-1]) for n, r in enumerate(held[FILES]) if n and r}
        anew, more = [], []
        for f in file_rows(items).values():
            row, old = at.get(f.id.partition("-")[0], (0, ""))
            if not row:
                more.append(f)
            elif old != f.id:
                anew += [_put(tabs[FILES], row, c, value) for c, value in enumerate(f.cells)]
        if not anew:
            break
        _change(drive, review.sheet_id, anew)
    there = {r[-1] for r in held[FINDINGS] if r}
    written = finding_rows(items)
    missing = [i for i in new if i.id not in there]
    rows = {FINDINGS: [written[i.id] for i in missing], FILES: [f.cells for f in more]}
    for title, lines in rows.items():
        if not lines:
            continue
        size = {"rowCount": max(len(held[title]) + len(lines), 2)}
        _change(drive, review.sheet_id, [{"updateSheetProperties": {
            "properties": {"sheetId": tabs[title], "gridProperties": size},
            "fields": "gridProperties.rowCount"}}])  # fmt: skip
        for start in range(0, len(lines), BATCH):
            drive.execute(
                drive.sheets.spreadsheets().values().update(
                    spreadsheetId=review.sheet_id,
                    range=f"'{title}'!A{len(held[title]) + start + 1}",
                    valueInputOption="RAW", body={"values": lines[start : start + BATCH]},
                )
            )  # fmt: skip
        after = {r[-1] for r in stored(drive, review.sheet_id, title) or [] if r}
        if not {r[-1] for r in lines} <= after:
            raise DriveError("The new rows did not all arrive. Run drivenorm review --renew again")
    _dress(drive, review.sheet_id, items)
    wider = []  # the filter has to take in the new rows, and keeps what the person set
    for title, sheet in _book(drive, review.sheet_id).items():
        old_filter = sheet.get("basicFilter", {})
        end = old_filter.get("range", {}).get("endRowIndex", 0)
        if title in COLUMNS and end < sheet["properties"]["gridProperties"]["rowCount"]:
            new_filter = old_filter | {"range": {"sheetId": tabs[title]}}
            wider.append({"setBasicFilter": {"filter": new_filter}})
    _change(drive, review.sheet_id, wider)
    show_outcomes(drive, review, items)


def remove(drive: Drive, review: Review, unfinished: bool = False) -> str:
    """Move the Sheet to the trash, if it is certain that it is this review and nothing
    else. Returns why it was left, or ""."""

    def look(meta: dict[str, Any] | None) -> str:
        said = (meta or {}).get("properties", {}).get(REPORT_KEY)
        if not (meta or {}).get("ownedByMe") or said != review.id:
            return "the file with its ID is not the Sheet that this review made"
        return ""

    meta = google.details(drive, review.sheet_id)
    if meta is None or meta.get("trashed"):
        return ""  # it is gone already
    if look(meta):
        return look(meta)
    if not unfinished and set(_book(drive, review.sheet_id)) != {*COLUMNS, ABOUT}:
        return "someone added or removed a tab, so it may hold something of yours"
    try:
        after = google.trash(drive, review.sheet_id, look)
    except google.Stopped as error:
        return str(error)
    if after and not after.get("trashed"):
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
