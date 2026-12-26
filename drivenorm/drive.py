"""Google Drive access. Google itself enforces that existing files stay as they are.

The two permissions asked for are "see all files" and "manage the files this
tool made". Neither allows a change to any other file, so a mistake in this
code cannot edit, move or delete one.
"""

from __future__ import annotations

import os
import random
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import google_auth_httplib2
import httplib2
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from httplib2.decode import DecodeLimitError, DecodeRatioError

from drivenorm.facts import FileFacts
from drivenorm.readers import gdoc, gsheet, gslides
from drivenorm.readers.local import Unreadable, read_office
from drivenorm.text import scan_name

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
]
FOLDER = "application/vnd.google-apps.folder"
OFFICE = "application/vnd.openxmlformats-officedocument."
GOOGLE_SHEET = "application/vnd.google-apps.spreadsheet"
FORMATS = {
    "application/vnd.google-apps.document": ("doc", "Google Doc"),
    GOOGLE_SHEET: ("sheet", "Google Sheet"),
    "application/vnd.google-apps.presentation": ("slide", "Google Slides"),
    OFFICE + "wordprocessingml.document": ("doc", "Word"),
    OFFICE + "spreadsheetml.sheet": ("sheet", "Excel"),
    OFFICE + "presentationml.presentation": ("slide", "PowerPoint"),
}
FILE_FIELDS = "id,name,mimeType,parents,modifiedTime,webViewLink,size"
MAX_OFFICE_BYTES = 50_000_000
# A sheet full of repeats compresses more than 100 to 1, which httplib2 takes for an
# attack above 10 MB. These answers come from Google, so only a size cap is kept.
MAX_ANSWER_BYTES = 1 << 30
MAX_CELLS_AT_ONCE = 100_000
# Google allows 60 Sheets reads a minute. Keeping to that beats being turned away.
SECONDS_PER_SHEETS_READ = 1.05
RETRY_STATUS = {429, 500, 502, 503, 504}
# How Google says that an API is switched off. The wording differs by API.
API_OFF = ("accessNotConfigured", "SERVICE_DISABLED", "has not been used in project")
RETRY_REASONS = ("rateLimitExceeded", "userRateLimitExceeded")

Json = dict[str, Any]


class DriveError(RuntimeError):
    """Something the person has to put right, said in plain words."""


def login(client_file: Path, token_file: Path) -> None:
    flow = InstalledAppFlow.from_client_secrets_file(str(client_file), SCOPES)
    save_token(flow.run_local_server(port=0), token_file)


def save_token(credentials: Credentials, token_file: Path) -> None:
    token_file.parent.mkdir(parents=True, exist_ok=True)
    # Created private, rather than made private afterwards.
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(credentials.to_json())


def load_credentials(token_file: Path) -> Credentials:
    if not token_file.exists():
        raise DriveError("Not signed in to Google yet. Run: drivenorm login CLIENT_FILE")
    credentials = Credentials.from_authorized_user_file(str(token_file), SCOPES)
    if not credentials.valid:
        try:
            credentials.refresh(Request())
        except RefreshError as error:
            raise DriveError("The Google sign-in has expired. Run drivenorm login again") from error
        save_token(credentials, token_file)
    return credentials


def new_http() -> httplib2.Http:
    return httplib2.Http(
        timeout=120, decode_limit_safe=MAX_ANSWER_BYTES, decode_limit_hard=MAX_ANSWER_BYTES
    )


def execute(
    request: Any,
    sleep: Callable[[float], None] = time.sleep,
    attempts: int = 10,
    **options: Any,
) -> Any:
    """Run a request, waiting longer after each 'too many requests', server error or
    lost connection. Every request but the report is a read, so repeating it is safe."""
    for attempt in range(attempts):
        try:
            return request.execute(**options)
        except (OSError, httplib2.ServerNotFoundError) as error:
            if attempt == attempts - 1:
                raise DriveError(
                    "The connection to Google was lost. Run this again to go on from here"
                ) from error
            sleep(min(2**attempt, 60) * random.uniform(0.75, 1.25))
        except HttpError as error:
            busy = error.resp.status in RETRY_STATUS or (
                error.resp.status == 403 and any(r in str(error) for r in RETRY_REASONS)
            )
            if not busy or attempt == attempts - 1:
                raise
            sleep(min(2**attempt, 60) * random.uniform(0.75, 1.25))
    raise AssertionError("unreachable")


def file_id(target: str) -> str:
    """The ID in a Drive link, or the text itself when it already is an ID."""
    match = re.search(r"/(?:d|folders)/([\w-]{15,})|[?&]id=([\w-]{15,})", target)
    if match:
        return match[1] or match[2]
    if re.fullmatch(r"[\w-]{15,}", target):
        return target
    raise DriveError(f"Not a Drive link, a Drive ID or a file on this computer: {target}")


class Pace:
    """Lets one caller through every ``seconds``, however many threads are waiting."""

    def __init__(self, seconds: float) -> None:
        self.seconds, self.next = seconds, 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            turn = max(now, self.next)
            self.next = turn + self.seconds
        time.sleep(turn - now)


class Drive:
    def __init__(
        self, drive: Any, docs: Any, sheets: Any, slides: Any, max_rows: int = 5000
    ) -> None:
        self.drive, self.docs, self.sheets, self.slides = drive, docs, sheets, slides
        self.max_rows = max_rows
        self.credentials: Credentials | None = None
        self._local = threading.local()
        self._sheets_pace = Pace(0)
        self.known: dict[str, Json] = {}  # folders seen so far

    @classmethod
    def connect(cls, token_file: Path, max_rows: int) -> Drive:
        credentials = load_credentials(token_file)
        services = [
            build(name, version, credentials=credentials, cache_discovery=False)
            for name, version in (
                ("drive", "v3"),
                ("docs", "v1"),
                ("sheets", "v4"),
                ("slides", "v1"),
            )
        ]
        drive = cls(*services, max_rows=max_rows)
        drive.credentials = credentials
        drive._sheets_pace = Pace(SECONDS_PER_SHEETS_READ)
        return drive

    def execute(self, request: Any) -> Any:
        """Each thread needs a connection of its own: httplib2 cannot share one."""
        if self.credentials is None:
            return execute(request)
        if not hasattr(self._local, "http"):
            self._local.http = google_auth_httplib2.AuthorizedHttp(
                self.credentials, http=new_http()
            )
        return execute(request, http=self._local.http)

    def list_files(self) -> list[Json]:
        """Every readable file the person owns, with its path added."""
        found: list[Json] = []
        token = None
        while True:
            answer = self.execute(
                self.drive.files().list(
                    q="'me' in owners and trashed = false",
                    fields=f"nextPageToken,incompleteSearch,files({FILE_FIELDS})",
                    pageSize=1000,
                    pageToken=token,
                )
            )
            if answer.get("incompleteSearch"):
                raise DriveError("Google returned only part of the file list. Try again")
            found += answer.get("files", [])
            token = answer.get("nextPageToken")
            if not token:
                break
        self.known |= {f["id"]: f for f in found if f["mimeType"] == FOLDER}
        files = [f for f in found if f["mimeType"] in FORMATS]
        for f in files:
            f["path"] = self.path(f)
        return files

    def get_file(self, target: str) -> Json:
        meta = self._meta(file_id(target))
        meta["path"] = self.path(meta)
        return meta

    def _meta(self, fid: str) -> Json:
        try:
            meta: Json = self.execute(self.drive.files().get(fileId=fid, fields=FILE_FIELDS))
            return meta
        except HttpError as error:
            if error.resp.status == 404:
                raise DriveError(f"No file with the ID {fid} that you can open") from error
            raise

    def path(self, meta: Json) -> str:
        names = [meta["name"]]
        parents = meta.get("parents")
        seen: set[str] = set()
        while parents and parents[0] not in seen:
            seen.add(parents[0])
            if parents[0] not in self.known:
                try:
                    self.known[parents[0]] = self._meta(parents[0])
                except DriveError:
                    break  # someone else's folder
            parent = self.known[parents[0]]
            parents = parent.get("parents")
            if parents:  # the top folder has no parent, and its name says nothing
                names.append(parent["name"])
        return "/".join(reversed(names))

    def read(self, meta: Json) -> FileFacts:
        if meta["mimeType"] not in FORMATS:
            raise Unreadable(
                f"{meta['name']}: not a Google Doc, Sheet or Slides file, or .docx, .xlsx or .pptx"
            )
        kind, fmt = FORMATS[meta["mimeType"]]
        facts = FileFacts(
            meta["id"], meta["name"], kind, fmt, path=meta["path"],
            url=meta.get("webViewLink", ""), modified=meta.get("modifiedTime", ""),
        )  # fmt: skip
        try:
            if fmt == "Google Doc":
                scan_name(facts)
                request = self.docs.documents().get(documentId=meta["id"], includeTabsContent=True)
                return gdoc.read(self.execute(request), facts)
            if fmt == "Google Sheet":
                scan_name(facts)
                return self._read_sheet(meta["id"], facts)
            if fmt == "Google Slides":
                scan_name(facts)
                decks = self.slides.presentations()
                request = decks.get(presentationId=meta["id"], fields=gslides.FIELDS)
                return gslides.read(self.execute(request), facts)
            if int(meta.get("size", 0)) > MAX_OFFICE_BYTES:
                raise Unreadable(f"{meta['name']}: larger than {MAX_OFFICE_BYTES // 10**6} MB")
            data = self.execute(self.drive.files().get_media(fileId=meta["id"]))
            return read_office(data, facts, self.max_rows)
        except (DecodeLimitError, DecodeRatioError) as error:
            raise Unreadable(f"{meta['name']}: Google's answer is too large") from error
        except HttpError as error:
            if error.resp.status == 403 and any(r in str(error) for r in API_OFF):
                raise DriveError(
                    "Turn on the Drive, Docs, Sheets and Slides APIs in your Google Cloud project,"
                    " then run this again"
                ) from error
            raise Unreadable(f"{meta['name']}: Google answered {error.resp.status}") from error

    def _read_sheet(self, fid: str, facts: FileFacts) -> FileFacts:
        api = self.sheets.spreadsheets()
        self._sheets_pace.wait()
        book = self.execute(api.get(spreadsheetId=fid, fields=gsheet.TAB_FIELDS))
        # Google allows few Sheets reads per minute, so small tabs share a request.
        batches: list[list[str]] = []
        room = 0
        for sheet in book.get("sheets", []):
            props = sheet["properties"]
            grid = props.get("gridProperties", {})
            if props.get("sheetType", "GRID") != "GRID" or not grid.get("rowCount"):
                continue
            rows = min(grid["rowCount"], self.max_rows)
            cells = rows * grid.get("columnCount", 1)
            if not batches or cells > room:
                batches.append([])
                room = MAX_CELLS_AT_ONCE
            room -= cells
            quoted = props["title"].replace("'", "''")
            batches[-1].append(f"'{quoted}'!1:{rows}")
        tabs = {}
        for ranges in batches:
            self._sheets_pace.wait()
            answer = self.execute(
                api.get(spreadsheetId=fid, ranges=ranges, fields=gsheet.CELL_FIELDS)
            )
            for sheet in answer["sheets"]:
                tabs[sheet["properties"]["title"]] = (sheet.get("data") or [{}])[0]
        return gsheet.read(book, tabs, facts, self.max_rows)
