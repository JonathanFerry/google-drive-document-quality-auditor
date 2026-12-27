"""Every request that changes a file of the person. No other module has one.

None of them deletes: what has to go is moved to the trash, where Google keeps it for 30
days. ``writer`` is always the separate sign-in that the person allowed to write.
"""

from __future__ import annotations

import html
import io
import time
from collections.abc import Iterable, Sequence

from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload
from httplib2.decode import DecodeLimitError, DecodeRatioError

from drivenorm.drive import (
    CONVERSION_KEY,
    FORMATS,
    STAGED,
    STATE_KEY,
    UNFINISHED_STATE,
    Drive,
    Json,
)
from drivenorm.normalize.book import CELL_FIELDS, TAB_FIELDS, Book
from drivenorm.normalize.models import Deck, Doc, Edit

Model = Doc | Deck | Book
FIELDS = (
    "id,name,mimeType,parents,modifiedTime,createdTime,size,md5Checksum,trashed,ownedByMe,shared,"
    "description,starred,properties,webViewLink,contentRestrictions(readOnly),"
    "capabilities(canEdit,canRename,canTrash,canMoveItemWithinDrive,canModifyContent)"
)
RECHECKS = 3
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


def why_not(meta: Json | None, capability: str) -> str:
    """Why this file must be left alone, or ""."""
    if meta is None or meta.get("trashed"):
        return "the file is gone or in the trash"
    if not meta.get("ownedByMe"):
        return "the file belongs to someone else"
    if any(r.get("readOnly") for r in meta.get("contentRestrictions", [])):
        return "the file is locked"
    if not meta.get("capabilities", {}).get(capability):
        return "Google does not allow this change for this file"
    return ""


def load(drive: Drive, meta: Json) -> Model:
    """The content of a Google file as it is now."""
    answer, kind = raw(drive, meta), FORMATS[meta["mimeType"]][0]
    if isinstance(answer, Book):
        return answer
    return Doc(answer) if kind == "doc" else Deck(answer)


def raw(drive: Drive, meta: Json) -> Json | Book:
    fid = meta["id"]
    try:
        kind = FORMATS[meta["mimeType"]][0]
        if kind == "doc":
            request = drive.docs.documents().get(
                documentId=fid, includeTabsContent=True, suggestionsViewMode="SUGGESTIONS_INLINE"
            )
            doc: Json = drive.execute(request)
            return doc
        if kind == "slide":
            decks = drive.slides.presentations()
            deck: Json = drive.execute(decks.get(presentationId=fid, fields=Deck.FIELDS))
            return deck
        return Book(*drive.book(fid, TAB_FIELDS, CELL_FIELDS))
    except (DecodeLimitError, DecodeRatioError) as error:
        raise ValueError("Google's answer is too large") from error


def comments(drive: Drive, fid: str, resolved: bool = False) -> dict[str, str]:
    """The open comments, or all of them: ID and the text each one is about."""
    found: dict[str, str] = {}
    token = None
    while True:
        request = drive.drive.comments().list(
            fileId=fid, pageSize=100, pageToken=token,
            fields="nextPageToken,comments(id,resolved,quotedFileContent/value)",
        )  # fmt: skip
        answer = drive.execute(request)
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


def edit(writer: Drive, meta: Json, model: Model, edits: Sequence[Edit]) -> None:
    """All of these edits or none. Documents and presentations take them only if nobody
    changed the file since ``model`` was read. Spreadsheets have no such condition."""
    fid, requests = meta["id"], model.requests(edits)
    body: Json = {"requests": requests}
    if isinstance(model, Book):
        if _typed_since(writer, fid, model, edits):
            raise ValueError("someone changed one of these cells a moment ago")
        batch = writer.sheets.spreadsheets().batchUpdate(spreadsheetId=fid, body=body)
    else:
        if not model.revision:
            raise ValueError("Google did not say which version of the file this is")
        body["writeControl"] = {"requiredRevisionId": model.revision}
        if isinstance(model, Doc):
            batch = writer.docs.documents().batchUpdate(documentId=fid, body=body)
        else:
            batch = writer.slides.presentations().batchUpdate(presentationId=fid, body=body)
    writer.execute(batch, once=True)


def _typed_since(writer: Drive, fid: str, model: Book, edits: Sequence[Edit]) -> bool:
    """A last look at just the cells that get another text, right before they do."""
    texts = model.texts(edits)
    places = list(texts)
    for n in range(0, len(places), LOOKED_UP):
        some = places[n : n + LOOKED_UP]
        answer = writer.execute(writer.sheets.spreadsheets().values().batchGet(
            spreadsheetId=fid, ranges=some, valueRenderOption="FORMULA"))  # fmt: skip
        for place, held in zip(some, answer.get("valueRanges", []), strict=True):
            if held.get("values", [[""]])[0][0] != texts[place]:
                return True
    return False


def undo_texts(writer: Drive, meta: Json, before: Book, edits: Iterable[Edit]) -> None:
    body = {"requests": before.undo(edits)}
    writer.execute(writer.sheets.spreadsheets().batchUpdate(spreadsheetId=meta["id"], body=body))


def rename(writer: Drive, fid: str, name: str) -> None:
    writer.execute(writer.drive.files().update(fileId=fid, body={"name": name}, fields="id"))


def move(writer: Drive, fid: str, old: str, new: str) -> None:
    request = writer.drive.files().update(
        fileId=fid, body={}, addParents=new, removeParents=old, fields="id"
    )
    writer.execute(request)


def trash(writer: Drive, fid: str) -> None:
    """Google keeps it for 30 days, and its owner can restore it."""
    writer.execute(writer.drive.files().update(fileId=fid, body={"trashed": True}, fields="id"))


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


def stage(writer: Drive, key: str, source: Json, name: str, target: str, data: bytes) -> Json:
    """Hand the bytes of an Office file to Google, to be turned into a Google file next to
    it. Its name says that it is not finished."""
    body = {
        "name": STAGED + name,
        "mimeType": target,
        "parents": source.get("parents", []),
        "properties": source.get("properties", {})
        | {CONVERSION_KEY: key, STATE_KEY: UNFINISHED_STATE},
    } | {k: source[k] for k in ("description", "starred") if source.get(k)}
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype=source["mimeType"], resumable=False)
    request = writer.drive.files().create(body=body, media_body=media, fields=FIELDS)
    made: Json = writer.execute(request, once=True)
    return made


def unveil(writer: Drive, fid: str, name: str) -> None:
    """The converted file gets its real name."""
    body = {"name": name, "properties": {STATE_KEY: "complete"}}
    writer.execute(writer.drive.files().update(fileId=fid, body=body, fields="id"))
