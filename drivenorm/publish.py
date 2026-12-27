"""Save an audit as a new Google Sheet. It only writes to files this tool made.

A report is made in steps that can each fail, so:
  - The file carries the report's ID as a property from the moment it exists. After a
    lost reply the Drive is searched for that ID before anything is made again.
  - It is called INCOMPLETE until every row has been written and read back.
  - Running the same check again finishes an unfinished report, or gives the link of
    the finished one. Then the times in it are those of the first run.

Google can make a file and lose the reply, and it cannot be told to make a file only once.
So no promise is made that there is never a second report: one computer saves one report at
a time and looks before it makes one, but two computers can both look and find none.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from googleapiclient.errors import HttpError

from drivenorm.audit import Audit
from drivenorm.drive import (
    GOOGLE_SHEET,
    REPORT_KEY,
    SERVER_ERRORS,
    STATE_KEY,
    UNFINISHED_STATE,
    ConnectionLost,
    Drive,
    DriveError,
)
from drivenorm.report import ABOUT, VISIBLE, WIDTHS, linked, links, tables, without_times

Rows = list[list[str]]

UNFINISHED = "INCOMPLETE - "
FIELDS = "id,name,webViewLink,properties,createdTime,parents,ownedByMe,trashed,driveId"
BATCH = 2000  # rows in one request
CREATE_ATTEMPTS = 3
RECHECKS = 3  # a new file can take a moment to show up in a search


def publish(drive: Drive, audit: Audit, title: str, font: str, remember: Callable[[str], None]
            ) -> tuple[str, bool]:  # fmt: skip
    """Returns the link, and whether the report is new. ``remember`` is told the file's ID
    as soon as there is one."""
    tabs, all_of_them = tables(audit), find(drive, audit.report_id)
    # One that is not in the person's own My Drive any more is left as it is.
    found = [f for f in all_of_them if not drive.why_outside(f)]
    done = [f for f in found if f["properties"].get(STATE_KEY) == "complete"]
    for report in done:
        # Someone may have changed it since. Then it is theirs: leave it, and make a new one.
        if all(_same(drive, report["id"], title, rows) for title, rows in tabs.items()):
            return str(report["webViewLink"]), False
    unfinished = [f for f in found if f not in done]
    report = (
        unfinished[0]
        if unfinished
        else create(drive, audit.report_id, UNFINISHED + title, {f["id"] for f in all_of_them})
    )
    remember(report["id"])
    try:
        fill(drive, report["id"], tabs, font)
        _present(drive, report["id"], links(audit))
        body = {"name": title, "properties": {STATE_KEY: "complete"}}
        rename = drive.drive.files().update(fileId=report["id"], body=body, fields="id")
        drive.own_sheet(report["id"], rename)
    except HttpError as error:
        raise DriveError(
            f"The report was not finished (Google answered {error.resp.status}). It is called "
            f"'{report['name']}'. Run the same check again to finish it"
        ) from error
    return str(report["webViewLink"]), True


def _present(drive: Drive, fid: str, opens: dict[str, list[list[str]]]) -> None:
    """Two tabs to read, with links to the files and to the places in them.
    The full evidence is in hidden ones."""
    api = drive.sheets.spreadsheets()
    tabs = api.get(spreadsheetId=fid, fields="sheets.properties(sheetId,title)")
    book = drive.own_sheet(fid, tabs)
    ids = {s["properties"]["title"]: s["properties"]["sheetId"] for s in book["sheets"]}
    requests: list[dict[str, Any]] = [
        {"updateSheetProperties": {"properties": {"sheetId": n, "hidden": True},
                                   "fields": "hidden"}}
        for title, n in ids.items() if title not in VISIBLE
    ]  # fmt: skip
    whole = {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}
    for title, widths in WIDTHS.items():
        tab = {"sheetId": ids[title]}
        requests.append({"repeatCell": {
            "range": tab, "cell": {"userEnteredFormat": whole},
            "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"}})  # fmt: skip
        for n, width in enumerate(widths):
            requests.append({"updateDimensionProperties": {
                "range": tab | {"dimension": "COLUMNS", "startIndex": n, "endIndex": n + 1},
                "properties": {"pixelSize": width}, "fields": "pixelSize"}})  # fmt: skip
        for start in range(0, len(opens[title]), BATCH):
            requests.append({"updateCells": {
                "start": tab | {"rowIndex": start + 1, "columnIndex": 0},
                "rows": [{"values": [*map(linked, urls)]}
                         for urls in opens[title][start : start + BATCH]],
                "fields": "userEnteredFormat.textFormat.link"}})  # fmt: skip
    links = [r for r in requests if "updateCells" in r]  # tens of thousands are many MB
    for some in ([r for r in requests if r not in links], *([r] for r in links)):
        drive.own_sheet(fid, api.batchUpdate(spreadsheetId=fid, body={"requests": some}))


def find(drive: Drive, report_id: str) -> list[dict[str, Any]]:
    """The reports with this ID, the oldest first."""
    q = f"trashed = false and properties has {{ key='{REPORT_KEY}' and value='{report_id}' }}"
    files: list[dict[str, Any]] = []
    token = None
    while True:
        request = drive.drive.files().list(
            q=q, fields=f"nextPageToken,files({FIELDS})", pageSize=100, pageToken=token
        )
        answer = drive.execute(request)
        files += answer.get("files", [])
        token = answer.get("nextPageToken")
        if not token:
            return sorted(files, key=lambda f: (f.get("createdTime", ""), f["id"]))


def stored(drive: Drive, fid: str, title: str) -> Rows | None:
    """What a tab of a Sheet of this tool holds, or None when there is no such tab any more.
    ``OutOfScope`` when the Sheet left the person's own My Drive."""
    request = drive.sheets.spreadsheets().values().get(spreadsheetId=fid, range=f"'{title}'")
    try:
        rows: Rows = drive.own_sheet(fid, request).get("values", [])
        return rows
    except HttpError as error:
        if error.resp.status == 400:
            return None
        raise


def trimmed(rows: Rows) -> Rows:
    """The one way in which Google's answer differs from what was sent: it leaves out empty
    cells at the end of a row, and empty rows at the end of a tab. Every other character
    comes back as it was, and is compared as it is."""
    rows = [r[: max((n + 1 for n, v in enumerate(r) if v != ""), default=0)] for r in rows]
    while rows and not rows[-1]:
        rows = rows[:-1]
    return rows


def _same(drive: Drive, fid: str, title: str, rows: Rows) -> bool:
    """Is this tab the same report, whenever each was made?"""
    held = stored(drive, fid, title)
    if held is None:
        return False
    return without_times(title, trimmed(held)) == without_times(title, trimmed(rows))


def create(drive: Drive, report_id: str, name: str, known: set[str]) -> dict[str, Any]:
    body = {
        "name": name,
        "mimeType": GOOGLE_SHEET,
        "properties": {REPORT_KEY: report_id, STATE_KEY: UNFINISHED_STATE},
    }
    for attempt in range(1, CREATE_ATTEMPTS + 1):
        try:
            request = drive.drive.files().create(body=body, fields=FIELDS)
            made: dict[str, Any] = drive.execute(request, once=True)
            return made
        except (ConnectionLost, HttpError) as error:
            unclear = isinstance(error, ConnectionLost) or error.resp.status in SERVER_ERRORS
            if not unclear:
                raise
            for check in range(RECHECKS):  # it may have been made all the same
                time.sleep(2 * (check + 1))
                made_after_all = [f for f in find(drive, report_id) if f["id"] not in known]
                if made_after_all:
                    return made_after_all[0]
            if attempt == CREATE_ATTEMPTS:
                raise DriveError("Google did not make the report. Run this again") from error
    raise AssertionError("unreachable")


def fill(drive: Drive, fid: str, tabs: dict[str, Rows], font: str) -> None:
    """Every step sets a state, so doing it twice gives the same as doing it once."""
    api = drive.sheets.spreadsheets()
    fields = "sheets.properties(sheetId,title)"

    def ids() -> dict[str, int]:
        book = drive.own_sheet(fid, api.get(spreadsheetId=fid, fields=fields))
        return {s["properties"]["title"]: s["properties"]["sheetId"] for s in book["sheets"]}

    def change(requests: list[dict[str, Any]]) -> None:
        drive.own_sheet(fid, api.batchUpdate(spreadsheetId=fid, body={"requests": requests}))

    for attempt in range(1, CREATE_ATTEMPTS + 1):  # a tab cannot be added twice, so look first
        sheet_ids = ids()
        new = [{"addSheet": {"properties": {"title": t}}} for t in tabs if t not in sheet_ids]
        old = [{"deleteSheet": {"sheetId": n}} for t, n in sheet_ids.items() if t not in tabs]
        if not new and not old:
            break
        try:
            body = {"requests": [*new, *old]}
            drive.own_sheet(fid, api.batchUpdate(spreadsheetId=fid, body=body), once=True)
        except (ConnectionLost, HttpError):
            if attempt == CREATE_ATTEMPTS:
                raise
    sheet_ids = ids()
    change([_grid(sheet_ids[t], rows) for t, rows in tabs.items()])
    for title, rows in tabs.items():
        values = api.values()
        drive.own_sheet(fid, values.clear(spreadsheetId=fid, range=f"'{title}'", body={}))
        for start in range(0, len(rows), BATCH):
            drive.own_sheet(
                fid,
                values.update(
                    spreadsheetId=fid,
                    range=f"'{title}'!A{start + 1}",
                    valueInputOption="RAW",  # text from a file is never run as a formula
                    body={"values": rows[start : start + BATCH]},
                ),
            )
        if trimmed(stored(drive, fid, title) or []) != trimmed([[*map(str, r)] for r in rows]):
            raise DriveError(
                f"The report's tab '{title}' is not what was sent. "
                "Run the same check again to finish it"
            )
    look = {"textFormat": {"fontFamily": font}}
    head = {"textFormat": {"fontFamily": font, "bold": True}}
    requests: list[dict[str, Any]] = []
    for title in tabs:
        sheet = {"sheetId": sheet_ids[title]}
        for area, style in ((sheet, look), (sheet | {"startRowIndex": 0, "endRowIndex": 1}, head)):
            requests.append(
                {"repeatCell": {"range": area, "cell": {"userEnteredFormat": style},
                                "fields": "userEnteredFormat.textFormat(fontFamily,bold)"}}
            )  # fmt: skip
        if title != ABOUT:
            requests.append({"setBasicFilter": {"filter": {"range": sheet}}})
    change(requests)


def _grid(sheet_id: int, rows: Rows) -> dict[str, Any]:
    # Google does not allow a tab in which every row is frozen.
    size = {"rowCount": max(len(rows), 2), "columnCount": len(rows[0]), "frozenRowCount": 1}
    fields = ",".join(f"gridProperties.{k}" for k in size)
    return {
        "updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": size},
            "fields": fields,
        }
    }
