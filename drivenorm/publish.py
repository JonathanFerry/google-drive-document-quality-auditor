"""Save an audit as a new Google Sheet. This is the only module that writes to Google.

A report is made in steps that can each fail, so:
  - The file carries the report's ID as a property from the moment it exists. After a
    lost reply the Drive is searched for that ID before anything is made again.
  - It is called INCOMPLETE until every row has been written and counted back.
  - Running the same check again finishes an unfinished report, or gives the link of
    the finished one.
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
    ConnectionLost,
    Drive,
    DriveError,
)
from drivenorm.report import tables

STATE_KEY = "drivenormState"
UNFINISHED = "INCOMPLETE - "
FIELDS = "id,name,webViewLink,properties,createdTime"
BATCH = 2000  # rows in one request
CREATE_ATTEMPTS = 3
RECHECKS = 3  # a new file can take a moment to show up in a search


def publish(drive: Drive, audit: Audit, title: str, font: str, remember: Callable[[str], None]
            ) -> str:  # fmt: skip
    """Returns the link. ``remember`` is told the file's ID as soon as there is one."""
    found = _find(drive, audit.report_id)
    if found and found["properties"].get(STATE_KEY) == "complete":
        return str(found["webViewLink"])
    report = found or _create(drive, audit.report_id, UNFINISHED + title)
    remember(report["id"])
    try:
        _fill(drive, report["id"], tables(audit), font)
        body = {"name": title, "properties": {STATE_KEY: "complete"}}
        drive.execute(drive.drive.files().update(fileId=report["id"], body=body, fields="id"))
    except HttpError as error:
        raise DriveError(
            f"The report was not finished (Google answered {error.resp.status}). It is called "
            f"'{report['name']}'. Run the same check again to finish it"
        ) from error
    return str(report["webViewLink"])


def _find(drive: Drive, report_id: str) -> dict[str, Any] | None:
    """The report with this ID; the oldest, should there be several."""
    q = f"trashed = false and properties has {{ key='{REPORT_KEY}' and value='{report_id}' }}"
    request = drive.drive.files().list(q=q, fields=f"files({FIELDS})", pageSize=10)
    files = drive.execute(request).get("files", [])
    return min(files, key=lambda f: (f.get("createdTime", ""), f["id"])) if files else None


def _create(drive: Drive, report_id: str, name: str) -> dict[str, Any]:
    body = {
        "name": name,
        "mimeType": GOOGLE_SHEET,
        "properties": {REPORT_KEY: report_id, STATE_KEY: "unfinished"},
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
                found = _find(drive, report_id)
                if found:
                    return found
            if attempt == CREATE_ATTEMPTS:
                raise DriveError("Google did not make the report. Run this again") from error
    raise AssertionError("unreachable")


def _fill(drive: Drive, fid: str, tabs: dict[str, list[list[str]]], font: str) -> None:
    """Every step sets a state, so doing it twice gives the same as doing it once."""
    api = drive.sheets.spreadsheets()
    fields = "sheets.properties(sheetId,title)"

    def ids() -> dict[str, int]:
        book = drive.execute(api.get(spreadsheetId=fid, fields=fields))
        return {s["properties"]["title"]: s["properties"]["sheetId"] for s in book["sheets"]}

    def change(requests: list[dict[str, Any]]) -> None:
        drive.execute(api.batchUpdate(spreadsheetId=fid, body={"requests": requests}))

    for attempt in range(1, CREATE_ATTEMPTS + 1):  # a tab cannot be added twice, so look first
        sheet_ids = ids()
        new = [{"addSheet": {"properties": {"title": t}}} for t in tabs if t not in sheet_ids]
        old = [{"deleteSheet": {"sheetId": n}} for t, n in sheet_ids.items() if t not in tabs]
        if not new and not old:
            break
        try:
            body = {"requests": [*new, *old]}
            drive.execute(api.batchUpdate(spreadsheetId=fid, body=body), once=True)
        except (ConnectionLost, HttpError):
            if attempt == CREATE_ATTEMPTS:
                raise
    sheet_ids = ids()
    change([_grid(sheet_ids[t], rows) for t, rows in tabs.items()])
    for title, rows in tabs.items():
        values = api.values()
        drive.execute(values.clear(spreadsheetId=fid, range=f"'{title}'!A1:Z", body={}))
        for start in range(0, len(rows), BATCH):
            drive.execute(
                values.update(
                    spreadsheetId=fid,
                    range=f"'{title}'!A{start + 1}",
                    valueInputOption="RAW",  # text from a file is never run as a formula
                    body={"values": rows[start : start + BATCH]},
                )
            )
        answer = drive.execute(values.get(spreadsheetId=fid, range=f"'{title}'!A1:A"))
        written = len(answer.get("values", []))
        if written != len(rows):
            raise DriveError(
                f"The report has {written:,} rows in '{title}' instead of {len(rows):,}. "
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
        if title != "About":
            requests.append({"setBasicFilter": {"filter": {"range": sheet}}})
    change(requests)


def _grid(sheet_id: int, rows: list[list[str]]) -> dict[str, Any]:
    # Google does not allow a tab in which every row is frozen.
    size = {"rowCount": max(len(rows), 2), "columnCount": len(rows[0]), "frozenRowCount": 1}
    fields = ",".join(f"gridProperties.{k}" for k in size)
    return {
        "updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": size},
            "fields": fields,
        }
    }
