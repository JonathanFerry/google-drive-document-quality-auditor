"""Google Drive access. Google itself enforces that existing files stay as they are.

The two permissions asked for are "see all files" and "manage the files this
tool made". Neither allows a change to any other file, so a mistake in this
code cannot edit, move or delete one. Everything here reads; publish.py writes.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import random
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Set
from pathlib import Path
from typing import Any

import google_auth_httplib2
import httplib2
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from httplib2.decode import DecodeLimitError, DecodeRatioError
from oauthlib.oauth2 import OAuth2Error

from drivenorm.facts import OUTSIDE, FileFacts
from drivenorm.files import write_private
from drivenorm.readers import gdoc, gsheet, gslides
from drivenorm.readers.cells import IMPORT_NOTE
from drivenorm.readers.local import MAX_BYTES, Unreadable, read_office
from drivenorm.store import settings_key
from drivenorm.text import scan_name

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
]
# For the changes that a person approved, and only then. It is a sign-in of its own, kept in
# another file. Nothing smaller can rename, move and convert files made without this tool.
WRITE_SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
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
FILE_FIELDS = (
    "id,name,mimeType,parents,modifiedTime,webViewLink,size,ownedByMe,trashed,properties,driveId,"
    "shortcutDetails"
)
REPORT_KEY = "drivenormReport"  # a property on every report this tool makes
CONVERSION_KEY = "drivenormConversion"  # and on a file that an Office file was turned into
STATE_KEY = "drivenormState"
UNFINISHED_STATE = "unfinished"
STAGED = "CONVERTING - "  # how the name of an unfinished conversion begins
APIS = (("drive", "v3"), ("docs", "v1"), ("sheets", "v4"), ("slides", "v1"))
ACCOUNT_KEY = "drivenorm_account"
# A sheet full of repeats compresses more than 100 to 1, which httplib2 takes for an
# attack above 10 MB. These answers come from Google, so only a size cap is kept.
MAX_ANSWER_BYTES = 200_000_000
MAX_CELLS_AT_ONCE = 100_000
MAX_CELLS_PER_FILE = 2_000_000
# Google allows 60 Sheets reads a minute. Keeping to that beats being turned away.
SECONDS_PER_SHEETS_READ = 1.05

SERVER_ERRORS = {500, 502, 503, 504}
# How Google says that an API is switched off. The wording differs by API.
API_OFF = ("accessNotConfigured", "SERVICE_DISABLED", "has not been used in project")
RATE_LIMITS = ("rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED")
NO_ACCESS = "insufficientFilePermissions"
USED_UP = ("dailyLimitExceeded", "storageQuotaExceeded")
LOST = (OSError, httplib2.ServerNotFoundError, http.client.HTTPException, TransportError)
ATTEMPTS = {"rate": 10, "server": 5, "lost": 7}

Json = dict[str, Any]


NO_WRITING = (
    "This would change files in your Drive, and you have not allowed that yet. To allow it, "
    "sign in once more: drivenorm login CLIENT_FILE --write"
)


class DriveError(RuntimeError):
    """Something the person has to put right, said in plain words. It stops the run."""

    for_every_file = False  # would any other request get this answer as well?


class StorageFull(DriveError):
    """Google refused to store another file. Changes in files that exist still work."""


class OutOfScope(DriveError):
    """A file that is not, or not any more, in the person's own My Drive."""


class ConnectionLost(DriveError):
    """No answer came. What was asked may or may not have been done."""


def login(client_file: Path, token_file: Path, scopes: list[str] = SCOPES) -> None:
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(client_file), scopes)
    except ValueError as error:
        raise DriveError(f"{client_file} is not an OAuth client file of a desktop app") from error
    try:
        credentials = flow.run_local_server(port=0)
    except OAuth2Error as error:
        raise DriveError("The sign-in was not finished. Run drivenorm login again") from error
    except Warning as error:  # how the library says that a box was left unticked
        raise DriveError("Tick both boxes on Google's page, then sign in again") from error
    if set(credentials.granted_scopes or scopes) != set(scopes):
        raise DriveError("Tick both boxes on Google's page, then sign in again")
    save_token(credentials, token_file)


def save_token(credentials: Credentials, token_file: Path, account: str = "") -> None:
    data = json.loads(credentials.to_json())
    if account:
        data[ACCOUNT_KEY] = account
    write_private(token_file, json.dumps(data))


def read_token(token_file: Path, wanted: list[str] = SCOPES) -> Json:
    if not token_file.exists():
        if wanted == WRITE_SCOPES:
            raise DriveError(NO_WRITING)
        raise DriveError("Not signed in to Google yet. Run: drivenorm login CLIENT_FILE")
    try:
        data = json.loads(token_file.read_text("utf-8"))
        scopes = set(data["scopes"])
    except (ValueError, KeyError, TypeError) as error:
        raise DriveError("The saved sign-in is damaged. Run drivenorm login again") from error
    if scopes != set(wanted):
        raise DriveError("The saved sign-in has other permissions. Run drivenorm login again")
    return dict(data)


def token_account(token_file: Path, scopes: list[str] = SCOPES) -> str:
    """The account the saved sign-in belongs to, or "" when it was never used."""
    return str(read_token(token_file, scopes).get(ACCOUNT_KEY, ""))


def load_credentials(token_file: Path, scopes: list[str] = SCOPES) -> Credentials:
    data = read_token(token_file, scopes)
    credentials: Credentials = Credentials.from_authorized_user_info(data, scopes)
    if not credentials.valid:
        try:
            credentials.refresh(Request())
        except RefreshError as error:
            raise DriveError("The Google sign-in has expired. Run drivenorm login again") from error
        except TransportError as error:
            raise ConnectionLost("Google could not be reached. Try again later") from error
        save_token(credentials, token_file, data.get(ACCOUNT_KEY, ""))
    return credentials


class _Once(httplib2.Http):  # type: ignore[misc]
    """httplib2 sends a request again by itself when the server hangs up without an answer.
    Then a file can be made twice, and nobody hears of the first one."""

    def _conn_request(self, conn: Any, *args: Any) -> Any:
        send, sent = conn.request, False

        def request(*args: Any, **more: Any) -> Any:
            nonlocal sent
            if sent:
                raise ConnectionResetError("no answer, and this must not be sent twice")
            sent = True
            return send(*args, **more)

        conn.request = request
        try:
            return super()._conn_request(conn, *args)
        finally:
            conn.request = send


def new_http(once: bool = False) -> httplib2.Http:
    return (_Once if once else httplib2.Http)(
        timeout=120, decode_limit_safe=MAX_ANSWER_BYTES, decode_limit_hard=MAX_ANSWER_BYTES
    )


def is_rate_limit(error: HttpError) -> bool:
    return error.resp.status == 429 or (
        error.resp.status == 403 and any(r in str(error) for r in RATE_LIMITS)
    )


def execute(
    request: Any,
    sleep: Callable[[float], None] | None = None,
    *,
    once: bool = False,
    before: Callable[[], None] | None = None,
    **options: Any,
) -> Any:
    """Run a request. What may pass is tried again, waiting longer each time.

    Too many requests, server errors and lost connections may pass. Everything else is
    an answer. ``once`` is for a request that must not be carried out twice: after an error
    that leaves this open, it is for the caller to look what happened. ``before`` is called
    right before each attempt, and stops it with an exception.
    """
    attempt = 0
    while True:
        attempt += 1
        least = 0
        if before:
            before()
        try:
            return request.execute(**options)
        except RefreshError as error:
            raise _for_every_file(
                "The Google sign-in has expired. Run drivenorm login again"
            ) from error
        except LOST as error:
            if once or attempt >= ATTEMPTS["lost"]:
                raise ConnectionLost(
                    "The connection to Google was lost. Run this again to go on from here"
                ) from error
        except HttpError as error:
            _stop_for_good(error)
            limited = is_rate_limit(error)
            if not limited and error.resp.status not in SERVER_ERRORS:
                raise
            if (once and not limited) or attempt >= ATTEMPTS["rate" if limited else "server"]:
                if limited:
                    raise _for_every_file(
                        "Google is limiting requests. Run this again later to go on from here"
                    ) from error
                raise
            asked = str(error.resp.get("retry-after", ""))
            if asked.isdecimal():
                least = min(int(asked), 120)
        wait = min(2 ** (attempt - 1), 60) * random.uniform(0.75, 1.25)
        (sleep or time.sleep)(max(wait, least))


def _for_every_file(said: str) -> DriveError:
    error = DriveError(said)
    error.for_every_file = True
    return error


def _stop_for_good(error: HttpError) -> None:
    """Errors that every other file would meet too."""
    text = str(error)
    if error.resp.status == 401:
        raise _for_every_file("Google no longer accepts the sign-in. Run drivenorm login again")
    if error.resp.status == 403 and any(r in text for r in API_OFF):
        raise _for_every_file(
            "Turn on the Drive, Docs, Sheets and Slides APIs in your Google Cloud project, "
            "then run this again"
        )
    if error.resp.status in (403, 429) and any(r in text for r in USED_UP):
        said = "The daily limit or the storage of this Google account is used up"
        raise StorageFull(said) if "storageQuotaExceeded" in text else _for_every_file(said)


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
        self.account = ""
        self.unsupported: dict[str, int] = {}  # files of other types in the last listing
        self._local = threading.local()
        self._sheets_pace = Pace(0)
        self.outside: set[str] = set()  # files of the person that the last listing left out
        # Folders seen since the last listing, for names and paths. Whether a file may be read or
        # changed is never decided with these: see why_outside.
        self.known: dict[str, Json] = {}
        self._root: str | None = None  # the ID of the top folder

    @classmethod
    def connect(cls, token_file: Path, max_rows: int, scopes: list[str] = SCOPES) -> Drive:
        """Sign in, and make sure that the sign-in still belongs to the same account."""
        credentials = load_credentials(token_file, scopes)
        services = {
            name: build(name, version, credentials=credentials, cache_discovery=False)
            for name, version in APIS
        }
        drive = cls(**services, max_rows=max_rows)
        drive.credentials = credentials
        drive._sheets_pace = Pace(SECONDS_PER_SHEETS_READ)
        user = drive.execute(drive.drive.about().get(fields="user/permissionId"))["user"]
        # A code for the account, not its address: it ends up in a folder name.
        drive.account = hashlib.sha256(user["permissionId"].encode()).hexdigest()[:16]
        data = read_token(token_file, scopes)
        if data.get(ACCOUNT_KEY) != drive.account:
            if data.get(ACCOUNT_KEY):
                raise DriveError("The saved sign-in changed accounts. Run drivenorm login again")
            write_private(token_file, json.dumps(data | {ACCOUNT_KEY: drive.account}))
        return drive

    def execute(self, request: Any, once: bool = False,
                before: Callable[[], None] | None = None) -> Any:  # fmt: skip
        """Each thread needs a connection of its own: httplib2 cannot share one."""
        if self.credentials is None:
            return execute(request, once=once, before=before)
        if once:  # on a new connection: an old one may have been closed meanwhile
            fresh = new_http(once=True)
            try:
                signed = google_auth_httplib2.AuthorizedHttp(self.credentials, http=fresh)
                return execute(request, once=True, before=before, http=signed)
            finally:
                fresh.close()
        if not hasattr(self._local, "http"):
            self._local.http = google_auth_httplib2.AuthorizedHttp(
                self.credentials, http=new_http()
            )
        return execute(request, once=once, before=before, http=self._local.http)

    def key(self, meta: Json) -> tuple[str, str]:
        """(format, the settings it is read with)"""
        kind, fmt = FORMATS[meta["mimeType"]]
        return fmt, settings_key(kind, self.max_rows)

    def list_files(self, not_these: Set[str] = frozenset()) -> list[Json]:
        """Every readable file the person owns, with its path added. Reports that this
        tool made are left out: they describe the Drive and are no part of its habits."""
        found: dict[str, Json] = {}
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
            found |= {f["id"]: f for f in answer.get("files", [])}
            token = answer.get("nextPageToken")
            if not token:
                break
        self.known = {i: f for i, f in found.items() if f["mimeType"] == FOLDER}
        mine, self.outside = [], set[str]()
        for i, f in found.items():
            if i in not_these or f["mimeType"] == FOLDER or is_report(f) or is_staged(f):
                continue
            if self.why_outside(f, self.known):  # they were listed a moment ago
                self.outside.add(i)
            else:
                mine.append(f)
        files = [f for f in mine if f["mimeType"] in FORMATS]
        others = Counter(f["mimeType"] for f in mine if f["mimeType"] not in FORMATS)
        self.unsupported = dict(sorted(others.items()))
        for f in files:
            f["path"], f["folder_ids"] = self.place(f)
        return files

    def why_outside(self, meta: Json, around: dict[str, Json] | None = None) -> str:
        """Why a file is none of this tool's business, or "". Everything that reads, compares
        or changes a file asks here: it has to belong to the person who signed in, and the
        folders around it have to lead to the top of that person's own My Drive. Each folder is
        looked up anew, because it can have moved. ``around`` takes them, and what it holds
        already is not looked up."""
        if meta.get("trashed"):
            return "it is in the trash"
        if not meta.get("ownedByMe"):
            return "it belongs to someone else"
        if meta.get("driveId"):
            return "it is in a shared drive"
        if self.place(meta, {} if around is None else around)[1][-1:] != [self.root]:
            return "it is not in a folder of your own My Drive"
        return ""

    def still_mine(self, fid: str) -> Json:
        """What Drive says about a file now, with its path. ``OutOfScope`` if it left the
        person's own My Drive. Any other error means that this is not known, and then the
        file must not be read either."""
        try:
            meta: Json = self.execute(self.drive.files().get(fileId=fid, fields=FILE_FIELDS))
        except HttpError as error:
            if _no_longer_open(error):
                raise OutOfScope("a file was deleted, or is not open to you any more") from error
            raise
        around: dict[str, Json] = {}
        why = self.why_outside(meta, around)
        if why:
            raise OutOfScope(f"{meta['name']}: {why}")
        meta["path"], meta["folder_ids"] = self.place(meta, around)
        return meta

    def own_sheet(self, fid: str, request: Any, once: bool = False) -> Any:
        """A request that reads or changes a Sheet this tool made. The person can have moved it
        or given it away, so that is looked up right before each attempt, and then it is neither
        read nor changed."""

        def look() -> None:
            try:
                meta = self.execute(self.drive.files().get(fileId=fid, fields=FILE_FIELDS))
            except HttpError as error:
                if _no_longer_open(error):
                    said = "The Sheet was deleted, or is not open to you any more"
                    raise OutOfScope(said) from error
                raise
            why = self.why_outside(meta | {"trashed": False})
            if why:
                raise OutOfScope(f"The Sheet '{meta['name']}' was left as it is: {why}")

        return self.execute(request, once=once, before=look)

    def whereabouts(self, fid: str) -> Json | None:
        """What Drive says about a file that is missing from a list, with its path. None: it is
        certain that it is not in the person's own My Drive any more. Google's answer about this
        very file counts. Without an answer nothing is known, and that ends the run."""
        try:
            meta: Json = self.execute(self.drive.files().get(fileId=fid, fields=FILE_FIELDS))
        except HttpError as error:
            if _no_longer_open(error):
                return None
            raise DriveError(
                "Google did not say whether a file of your baseline is still in your My Drive "
                f"(it answered {error.resp.status}), so nothing was compared. Try again later"
            ) from error
        around: dict[str, Json] = {}
        if self.why_outside(meta, around):
            return None
        meta["path"], meta["folder_ids"] = self.place(meta, around)
        return meta

    def get_file(self, target: str) -> Json:
        """One file by its link, within the same limits as a scan of the whole Drive. A
        shortcut stands for the file that it leads to."""
        meta = self._meta(file_id(target))
        if meta["mimeType"] == SHORTCUT:
            to = meta.get("shortcutDetails", {}).get("targetId", "")
            if not to:
                raise DriveError(f"{meta['name']} is a shortcut that leads nowhere")
            meta = self._meta(to)
        name = meta["name"]
        if meta["mimeType"] == FOLDER:
            raise DriveError(f"{name} is a folder. Use --folder with its path")
        if meta["mimeType"] not in FORMATS:
            raise DriveError(f"{name}: not a Google or Office document")
        if is_report(meta):
            raise DriveError(f"{name} is a report made by drivenorm, so it is not checked")
        if is_staged(meta):
            raise DriveError(f"{name} is a conversion that is not finished")
        around: dict[str, Json] = {}
        why = self.why_outside(meta, around)
        if why:
            raise DriveError(f"{name} is not checked: {why}")
        meta["path"], meta["folder_ids"] = self.place(meta, around)
        return meta

    def _meta(self, fid: str) -> Json:
        try:
            meta: Json = self.execute(self.drive.files().get(fileId=fid, fields=FILE_FIELDS))
            return meta
        except HttpError as error:
            if error.resp.status == 404:
                raise DriveError(f"No file with the ID {fid} that you can open") from error
            raise

    @property
    def root(self) -> str:
        """The ID of the top folder."""
        if self._root is None:
            self._root = str(self._meta("root")["id"])
        return self._root

    def place(self, meta: Json, around: dict[str, Json] | None = None) -> tuple[str, list[str]]:
        """The path of a file, and the IDs of the folders around it, the nearest first.
        ``around`` holds the folders that need not be looked up: by default those of the last
        listing."""
        around = self.known if around is None else around
        if meta["id"] == self.root:
            return "", [self.root]
        names, ids = [meta["name"]], list[str]()
        seen: set[str] = set()
        while (parent := next(iter(meta.get("parents", [])), None)) != self.root:
            if parent and parent not in seen:
                ids.append(parent)
            if parent is None or parent in seen or not (above := self._folder(parent, around)):
                names.append(OUTSIDE)
                break
            seen.add(parent)
            meta = above
            names.append(meta["name"])
        else:
            ids.append(self.root)
        return "/".join(reversed(names)), ids

    def _folder(self, fid: str, around: dict[str, Json]) -> Json | None:
        """None for a folder of someone else that this account cannot open."""
        if fid not in around:
            try:
                around[fid] = self._meta(fid)
            except DriveError as error:
                if isinstance(error.__cause__, HttpError) and "No file" in str(error):
                    return None
                raise
        return around[fid]

    def read(self, meta: Json) -> FileFacts:
        """The contents of a file. It can have waited in a queue since it was listed. So its
        owner and the folders around it are looked up right before each request, also before
        each new attempt, and ``OutOfScope`` ends the reading."""
        kind, fmt = FORMATS[meta["mimeType"]]
        first: list[Json] = []

        def look() -> None:
            first.append(self.still_mine(meta["id"]))

        def facts() -> FileFacts:
            # As it was before the first request. If it changes later, the next scan sees that.
            now = first[0]
            made = FileFacts(
                now["id"], now["name"], kind, fmt, path=now["path"],
                url=now.get("webViewLink", ""), modified=now.get("modifiedTime", ""),
                folder_ids=now["folder_ids"],
            )  # fmt: skip
            if made.is_google:
                scan_name(made)
            return made

        try:
            if fmt == "Google Doc":
                request = self.docs.documents().get(
                    documentId=meta["id"],
                    includeTabsContent=True,
                    # The text as it stands. By default, suggested deletions count as text.
                    suggestionsViewMode="PREVIEW_WITHOUT_SUGGESTIONS",
                )
                return gdoc.read(self.execute(request, before=look), facts())
            if fmt == "Google Sheet":
                return self._read_sheet(meta["id"], facts, look)
            if fmt == "Google Slides":
                decks = self.slides.presentations()
                request = decks.get(presentationId=meta["id"], fields=gslides.FIELDS)
                return gslides.read(self.execute(request, before=look), facts())
            if int(meta.get("size", 0)) > MAX_BYTES:
                raise Unreadable(f"{meta['name']}: larger than {MAX_BYTES // 10**6} MB")
            data = self.execute(self.drive.files().get_media(fileId=meta["id"]), before=look)
            return read_office(data, facts(), self.max_rows)
        except (DecodeLimitError, DecodeRatioError) as error:
            raise Unreadable(f"{meta['name']}: Google's answer is too large") from error
        except HttpError as error:
            raise Unreadable(f"{meta['name']}: Google answered {error.resp.status}") from error
        except Unreadable:
            raise
        except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as error:
            # A shape nobody thought of. It must not cost the person the other files.
            why = f"the program failed on this file ({type(error).__name__})"
            raise Unreadable(f"{meta['name']}: {why}") from error

    def _read_sheet(self, fid: str, about: Callable[[], FileFacts],
                    look: Callable[[], None]) -> FileFacts:  # fmt: skip
        book, tabs = self.book(fid, gsheet.TAB_FIELDS, gsheet.CELL_FIELDS, look)
        facts = gsheet.read(book, tabs, about(), self.max_rows)
        try:
            left = self.import_comments(fid, look)
        except HttpError as error:  # the cells are worth more than the comments
            left = []
            facts.notes.append(f"Its comments could not be read ({error.resp.status})")
        for said in left:
            facts.add("import comment", "comment from the Excel import", where="comment",
                      snippet=said)  # fmt: skip
        return facts

    def import_comments(self, fid: str, before: Callable[[], None] | None = None) -> list[str]:
        """What Excel's import left behind as real comments, which are not in the cells."""
        found: list[str] = []
        token = None
        while True:
            answer = self.execute(self.drive.comments().list(
                fileId=fid, pageSize=100, pageToken=token,
                fields="nextPageToken,"
                       "comments(content,resolved,quotedFileContent/value)"),
                before=before)  # fmt: skip
            for c in answer.get("comments", []):
                if IMPORT_NOTE in c.get("content", "").lower() and not c.get("resolved"):
                    cell = c.get("quotedFileContent", {}).get("value", "")
                    found.append(f"on “{cell}”: {c['content']}" if cell else c["content"])
            token = answer.get("nextPageToken")
            if not token:
                return found

    def book(self, fid: str, tab_fields: str, cell_fields: str,
             before: Callable[[], None] | None = None
             ) -> tuple[Json, dict[str, Json]]:  # fmt: skip
        """A spreadsheet and the cells of each of its tabs, up to the row limit."""
        api = self.sheets.spreadsheets()
        self._sheets_pace.wait()
        book = self.execute(api.get(spreadsheetId=fid, fields=tab_fields), before=before)
        batches, tabs = plan_reads(book, self.max_rows)
        for ranges in batches:
            self._sheets_pace.wait()
            answer = self.execute(
                api.get(spreadsheetId=fid, ranges=ranges, fields=cell_fields), before=before
            )
            for sheet in answer["sheets"]:
                for part in sheet.get("data", []):
                    tab = tabs[sheet["properties"]["title"]]
                    # Google leaves out empty rows at the end of a part.
                    missing = part.get("startRow", 0) - len(tab["rowData"])
                    tab["rowData"] += [{}] * missing + part.get("rowData", [])
                    tab["rowMetadata"] += part.get("rowMetadata", [])
                    tab["columnMetadata"] = part.get("columnMetadata", [])  # each part has all
        return book, tabs


def _no_longer_open(error: HttpError) -> bool:
    """Deleted, or not open to this account any more."""
    return error.resp.status == 404 or (error.resp.status == 403 and NO_ACCESS in str(error))


def is_staged(meta: Json) -> bool:
    """A conversion that is not finished: the Office file is still the one that counts.
    A person who keeps such a file gives it another name, and then it is one of theirs."""
    said = meta.get("properties", {})
    unfinished = CONVERSION_KEY in said and said.get(STATE_KEY) == UNFINISHED_STATE
    return unfinished and meta["name"].startswith(STAGED)


def is_report(meta: Json) -> bool:
    return REPORT_KEY in meta.get("properties", {})


def plan_reads(book: Json, max_rows: int) -> tuple[list[list[str]], dict[str, Json]]:
    """Which cells to ask for in which request, and a place for each tab's answer.

    Google allows few Sheets reads per minute, so small tabs share a request. A big tab
    is split, and a file that is too big altogether is read in part, which its report
    then says.
    """
    batches: list[list[str]] = []
    tabs: dict[str, Json] = {}
    room, left = 0, MAX_CELLS_PER_FILE
    for sheet in book.get("sheets", []):
        props = sheet["properties"]
        grid = props.get("gridProperties", {})
        if props.get("sheetType", "GRID") != "GRID" or not grid.get("rowCount"):
            continue
        columns = max(grid.get("columnCount", 1), 1)
        rows = min(grid["rowCount"], max_rows, left // columns)
        left -= rows * columns
        tabs[props["title"]] = {"rowData": [], "rowMetadata": [], "columnMetadata": [],
                                "rowsRead": rows}  # fmt: skip
        quoted = props["title"].replace("'", "''")
        step = max(MAX_CELLS_AT_ONCE // columns, 1)
        for first in range(1, rows + 1, step):
            last = min(first + step - 1, rows)
            cells = (last - first + 1) * columns
            if not batches or cells > room:
                batches.append([])
                room = MAX_CELLS_AT_ONCE
            room -= cells
            batches[-1].append(f"'{quoted}'!{first}:{last}")
    return batches, tabs
