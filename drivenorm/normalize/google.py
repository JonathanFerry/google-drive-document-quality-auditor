"""Every request that changes a file of the person. No other module has one.

None of them deletes: what has to go is moved to the trash, where Google keeps it for 30
days. ``writer`` is always the separate sign-in that the person allowed to write.
"""

from __future__ import annotations

import html
import io
import time
from collections.abc import Callable, Sequence

from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload
from httplib2.decode import DecodeLimitError, DecodeRatioError

from drivenorm.drive import (
    CONVERSION_KEY,
    FORMATS,
    SERVER_ERRORS,
    STAGED,
    STATE_KEY,
    UNFINISHED_STATE,
    ConnectionLost,
    Drive,
    Json,
)
from drivenorm.normalize.book import CELL_FIELDS, TAB_FIELDS, Book
from drivenorm.normalize.models import Deck, Doc, Edit

Model = Doc | Deck | Book
Before = Callable[[], None] | None  # what is done right before each attempt of a request
FIELDS = (
    "id,name,mimeType,parents,modifiedTime,createdTime,size,md5Checksum,trashed,ownedByMe,shared,driveId,"
    "description,starred,properties,webViewLink,contentRestrictions(readOnly),"
    "capabilities(canEdit,canRename,canTrash,canMoveItemWithinDrive,canModifyContent)"
)
RECHECKS = 3
ATTEMPTS = 3
LOOKED_UP = 100  # cells in one request


def details(drive: Drive, fid: str) -> Json | None:
    """What Drive says about a file now. None when there is no such file."""
    try:
        meta: Json = drive.execute(drive.drive.files().get(fileId=fid, fields=FIELDS))
        return meta
    except HttpError as error:
        if error.resp.status == 404:
            return None
        raise


def outside(drive: Drive, meta: Json | None) -> str:
    """Why this file must not even be read, or ""."""
    if meta is None:
        return "the file is gone or in the trash"
    return drive.why_outside(meta).replace("it ", "the file ", 1)


def why_not(drive: Drive, meta: Json | None, capability: str) -> str:
    """Why this file must be left alone, or ""."""
    if meta is None or meta.get("trashed"):
        return "the file is gone or in the trash"
    why = outside(drive, meta)
    if why:
        return why
    if any(r.get("readOnly") for r in meta.get("contentRestrictions", [])):
        return "the file is locked"
    if not meta.get("capabilities", {}).get(capability):
        return "Google does not allow this change for this file"
    return ""


def load(drive: Drive, meta: Json, before: Before = None) -> Model:
    """The content of a Google file as it is now."""
    answer, kind = raw(drive, meta, before), FORMATS[meta["mimeType"]][0]
    if isinstance(answer, Book):
        return answer
    return Doc(answer) if kind == "doc" else Deck(answer)


def raw(drive: Drive, meta: Json, before: Before = None) -> Json | Book:
    fid = meta["id"]
    try:
        kind = FORMATS[meta["mimeType"]][0]
        if kind == "doc":
            request = drive.docs.documents().get(
                documentId=fid, includeTabsContent=True, suggestionsViewMode="SUGGESTIONS_INLINE"
            )
            doc: Json = drive.execute(request, before=before)
            return doc
        if kind == "slide":
            decks = drive.slides.presentations()
            request = decks.get(presentationId=fid, fields=Deck.FIELDS)
            deck: Json = drive.execute(request, before=before)
            return deck
        return Book(*drive.book(fid, TAB_FIELDS, CELL_FIELDS, before))
    except (DecodeLimitError, DecodeRatioError) as error:
        raise ValueError("Google's answer is too large") from error


def comments(drive: Drive, fid: str, resolved: bool = False, before: Before = None
             ) -> dict[str, str]:  # fmt: skip
    """The open comments, or all of them: ID and the text each one is about."""
    found: dict[str, str] = {}
    token = None
    while True:
        request = drive.drive.comments().list(
            fileId=fid, pageSize=100, pageToken=token,
            fields="nextPageToken,comments(id,resolved,quotedFileContent/value)",
        )  # fmt: skip
        answer = drive.execute(request, before=before)
        for c in answer.get("comments", []):
            if resolved or not c.get("resolved"):
                quoted = c.get("quotedFileContent", {}).get("value", "")
                found[c["id"]] = html.unescape(quoted).strip()
        token = answer.get("nextPageToken")
        if not token:
            return found


def namesakes(drive: Drive, folder: str, name: str) -> list[str]:
    """The files of this name in this folder."""
    said = name.replace("\\", "\\\\").replace("'", "\\'")
    q = f"'{folder}' in parents and name = '{said}' and trashed = false"
    answer = drive.execute(drive.drive.files().list(q=q, fields="files(id,name)", pageSize=100))
    return [f["id"] for f in answer.get("files", []) if f["name"] == name]


# -- requests that change something ---------------------------------------------------------
#
# Right before each of them, also before each new attempt, the file is looked up. ``Look`` says
# why it must not be changed after all, or "".

Look = Callable[[Json | None], str]


class Stopped(Exception):
    """A last look said no. ``sent``: an earlier attempt may have arrived."""

    def __init__(self, why: str, sent: bool = False) -> None:
        super().__init__(why)
        self.sent = sent


def _stop(writer: Drive, fid: str, look: Look) -> None:
    why = look(details(writer, fid))
    if why:
        raise Stopped(why)


def still_open(drive: Drive, fid: str) -> Callable[[], None]:
    """For right before each request that reads a file, and before each new attempt: is it still
    in the person's own My Drive? If not, ``Stopped``."""
    return lambda: _stop(drive, fid, lambda meta: outside(drive, meta))


def _change(writer: Drive, fid: str, look: Look, done: Callable[[Json], bool], body: Json,
            **more: str) -> Json:  # fmt: skip
    """Change what Drive says about a file. After a lost or a refusing answer the file says
    whether it was done. Returns what Drive says afterwards."""
    lost = False
    for attempt in range(1, ATTEMPTS + 1):
        if lost:
            time.sleep(2 * attempt)
            meta = details(writer, fid)
            if meta and done(meta):
                return meta
        request = writer.drive.files().update(fileId=fid, body=body, fields="id", **more)
        try:
            writer.execute(request, once=True, before=lambda: _stop(writer, fid, look))
            break
        except Stopped as error:
            meta = details(writer, fid) if lost else None
            if meta and done(meta):
                return meta  # it had only been late
            error.sent = lost
            raise
        except ConnectionLost:
            if attempt == ATTEMPTS:
                return _late(writer, fid, done)
            lost = True
        except HttpError as error:
            if error.resp.status not in SERVER_ERRORS:
                meta = details(writer, fid)
                if meta and done(meta):
                    return meta
                raise
            if attempt == ATTEMPTS:
                return _late(writer, fid, done)
            lost = True
    try:
        return details(writer, fid) or {}
    except HttpError as error:  # this is not a refusal: the change was made
        raise ConnectionLost("Google took a change and did not say how the file is now. Run "
                             "drivenorm preview and apply again: that is looked at first"
                             ) from error  # fmt: skip


def _late(writer: Drive, fid: str, done: Callable[[Json], bool]) -> Json:
    """The last answer was lost too. Did the change arrive all the same?"""
    time.sleep(2)
    meta = details(writer, fid)
    if meta and done(meta):
        return meta
    raise ConnectionLost("Google's answer was lost several times. Run drivenorm preview and apply "
                         "again: what was not finished is looked at first")  # fmt: skip


def edit(writer: Drive, meta: Json, model: Model, edits: Sequence[Edit], look: Look) -> None:
    """All of these edits or none. Documents and presentations take them only if nobody
    changed the file since ``model`` was read. Spreadsheets have no such condition."""
    fid, requests = meta["id"], model.requests(edits)
    body: Json = {"requests": requests}
    if isinstance(model, Book):
        texts = model.texts(edits)
        batch = writer.sheets.spreadsheets().batchUpdate(spreadsheetId=fid, body=body)
    else:
        if not model.revision:
            raise ValueError("Google did not say which version of the file this is")
        body["writeControl"] = {"requiredRevisionId": model.revision}
        if isinstance(model, Doc):
            batch = writer.docs.documents().batchUpdate(documentId=fid, body=body)
        else:
            batch = writer.slides.presentations().batchUpdate(presentationId=fid, body=body)

    def before() -> None:
        if isinstance(model, Book) and not _still_say(writer, fid, texts):
            raise ValueError("someone changed one of these cells a moment ago")
        _stop(writer, fid, look)  # last, because many cells take a while

    writer.execute(batch, once=True, before=before)


def _still_say(writer: Drive, fid: str, texts: dict[str, str]) -> bool:
    """A last look at just the cells that get another text, right before they do. Between
    this look and the writing there is a moment that Google Sheets offers no way to close."""
    places = list(texts)
    for n in range(0, len(places), LOOKED_UP):
        some = places[n : n + LOOKED_UP]
        answer = writer.execute(writer.sheets.spreadsheets().values().batchGet(
            spreadsheetId=fid, ranges=some, valueRenderOption="FORMULA"),
            before=still_open(writer, fid))  # fmt: skip
        for place, held in zip(some, answer.get("valueRanges", []), strict=True):
            if held.get("values", [[""]])[0][0] != texts[place]:
                return False
    return True


def undo_texts(writer: Drive, meta: Json, before: Book, edits: Sequence[Edit], look: Look) -> None:
    """Put texts back, but only over the very texts that this tool wrote."""
    fid = meta["id"]

    def ready() -> None:
        if not _still_say(writer, fid, before.texts(edits, after=True)):
            raise ValueError("someone changed one of these cells a moment ago")
        _stop(writer, fid, look)

    for attempt in range(1, ATTEMPTS + 1):
        if attempt > 1:
            time.sleep(2 * attempt)
            if _still_say(writer, fid, before.texts(edits)):
                return  # it had arrived
        body = {"requests": before.undo(edits)}
        request = writer.sheets.spreadsheets().batchUpdate(spreadsheetId=fid, body=body)
        try:
            writer.execute(request, once=True, before=ready)
            return
        except ValueError:
            if attempt > 1 and _still_say(writer, fid, before.texts(edits)):
                return
            raise
        except (ConnectionLost, HttpError) as error:
            if isinstance(error, HttpError) and error.resp.status not in SERVER_ERRORS:
                raise
            if attempt == ATTEMPTS:
                time.sleep(2)
                if _still_say(writer, fid, before.texts(edits)):
                    return
                raise ValueError("Google's answer was lost") from error


def rename(writer: Drive, fid: str, name: str, look: Look) -> Json:
    return _change(writer, fid, look, lambda m: m.get("name") == name, {"name": name})


def move(writer: Drive, fid: str, old: str, new: str, look: Look) -> Json:
    return _change(writer, fid, look, lambda m: m.get("parents") == [new], {},
                   addParents=new, removeParents=old)  # fmt: skip


def trash(writer: Drive, fid: str, look: Look) -> Json:
    """Google keeps it for 30 days, and its owner can restore it."""
    return _change(writer, fid, look, lambda m: bool(m.get("trashed")), {"trashed": True})


def restore(writer: Drive, fid: str, look: Look) -> Json:
    """Only for what this tool put there a moment ago."""
    return _change(writer, fid, look, lambda m: not m.get("trashed"), {"trashed": False})


def staged(writer: Drive, key: str) -> list[Json]:
    """Files that were made for this conversion and are not in the trash."""
    q = f"trashed = false and properties has {{ key='{CONVERSION_KEY}' and value='{key}' }}"
    answer = writer.execute(writer.drive.files().list(q=q, fields=f"files({FIELDS})", pageSize=100))
    files: list[Json] = answer.get("files", [])
    return files


def wait_for_staged(writer: Drive, key: str) -> Json | None:
    """After a lost answer: was it made all the same? It can take a moment to show up."""
    for check in range(RECHECKS):
        time.sleep(2 * (check + 1))
        made = staged(writer, key)
        if made:
            return made[0]
    return None


def is_ours(meta: Json, key: str) -> bool:
    """Was this file made for this conversion, and is it still not finished?"""
    said = meta.get("properties", {})
    return bool(said.get(CONVERSION_KEY) == key and said.get(STATE_KEY) == UNFINISHED_STATE
                and meta["name"].startswith(STAGED))  # fmt: skip


def stage(writer: Drive, key: str, source: Json, name: str, target: str, data: bytes,
          look: Look) -> Json:  # fmt: skip
    """Hand the bytes of an Office file to Google, to be turned into a Google file next to
    it. Its name says that it is not finished. ``look`` is about the Office file: where that
    is, the new one is made."""
    body = {
        "name": STAGED + name,
        "mimeType": target,
        "parents": source.get("parents", []),
        "properties": source.get("properties", {})
        | {CONVERSION_KEY: key, STATE_KEY: UNFINISHED_STATE},
    } | {k: source[k] for k in ("description", "starred") if source.get(k)}
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype=source["mimeType"], resumable=False)
    request = writer.drive.files().create(body=body, media_body=media, fields=FIELDS)
    made: Json = writer.execute(
        request, once=True, before=lambda: _stop(writer, source["id"], look)
    )
    return made


def unveil(writer: Drive, fid: str, name: str, look: Look) -> Json:
    """The converted file gets its real name."""
    body = {"name": name, "properties": {STATE_KEY: "complete"}}
    return _change(
        writer,
        fid,
        look,
        lambda m: m.get("name") == name and m.get("properties", {}).get(STATE_KEY) == "complete",
        body,
    )
