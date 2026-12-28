"""An in-memory Google Drive that can be told to fail. It holds made-up files only."""

from __future__ import annotations

import copy
import functools
import itertools
import json
import re
from pathlib import Path
from types import SimpleNamespace

import googleapiclient.discovery_cache
import httplib2
from googleapiclient.errors import HttpError

from drivenorm import cli, drive

DOC = "application/vnd.google-apps.document"
SHEET = "application/vnd.google-apps.spreadsheet"
SLIDES = "application/vnd.google-apps.presentation"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class Request:
    def __init__(self, answer):
        self.answer = answer

    def execute(self, **_):
        answer = self.answer() if callable(self.answer) else self.answer
        if isinstance(answer, BaseException):
            raise answer
        return copy.deepcopy(answer)


def http_error(status: int, reason: str = "", **headers) -> HttpError:
    response = httplib2.Response({"status": status, **headers})
    response.reason = reason
    return HttpError(response, reason.encode())


def doc_json(*texts, font="Georgia", size=12, bullets=()):
    """What documents.get returns. ``bullets`` is (level, glyph, text)."""
    style = {"weightedFontFamily": {"fontFamily": font}, "fontSize": {"magnitude": size}}

    def paragraph(text, **more):
        run = {"textRun": {"content": text + "\n", "textStyle": style}}
        look = {"namedStyleType": "NORMAL_TEXT", "lineSpacing": 115}
        return {"paragraph": {"elements": [run], "paragraphStyle": look, **more}}

    content = [paragraph(t) for t in texts]
    lists = {}
    for n, (level, glyph, text) in enumerate(bullets):
        levels = [{"glyphSymbol": glyph}] * (level + 1)
        lists[f"L{n}"] = {"listProperties": {"nestingLevels": levels}}
        content.append(paragraph(text, bullet={"listId": f"L{n}", "nestingLevel": level}))
    tab = {"body": {"content": content}, "lists": lists}
    return {"tabs": [{"tabProperties": {"title": "Tab 1"}, "documentTab": tab}]}


class FakeGoogle:
    """One account's Drive. ``fail[(call, file id)]`` is a list of errors to raise in turn."""

    def __init__(self, account="account-a"):
        self.account = account
        self.metas = {"root": {"id": "root", "name": "Top", "mimeType": drive.FOLDER}}
        self.content = {}
        self.batches = []  # every change of a spreadsheet's look or structure
        self.grids = {}  # what was written to spreadsheets: id -> tab -> rows
        self.tabs = {}
        self.fail = {}
        self.row_heights = True
        self.calls = []
        self.ids = itertools.count(1)
        self.said = {}  # file ID: its comments

    # -- setting up ----------------------------------------------------------

    def folder(self, name, parent="root"):
        fid = f"folder-{name}"
        self.metas[fid] = {"id": fid, "name": name, "mimeType": drive.FOLDER, "parents": [parent]}
        return fid

    def add(self, fid, name, content, parent="root", mime=DOC, **more):
        self.metas[fid] = {
            "id": fid, "name": name, "mimeType": mime, "parents": [parent], "ownedByMe": True,
            "modifiedTime": "2026-01-01T00:00:00Z", "webViewLink": f"https://example.test/{fid}",
            **more,
        }  # fmt: skip
        self.content[fid] = content

    def change(self, fid, content=None, when="2026-02-02T00:00:00Z"):
        self.metas[fid]["modifiedTime"] = when
        if content is not None:
            self.content[fid] = content

    def reads(self, call):
        return [fid for name, fid in self.calls if name == call]

    def _answer(self, call, fid, answer):
        def go():
            self.calls.append((call, fid))
            waiting = self.fail.get((call, fid)) or self.fail.get((call, "*"))
            if waiting:
                error = waiting.pop(0) if isinstance(waiting, list) else waiting
                if error is not None:
                    if getattr(error, "committed", False):
                        answer()
                    raise error
            return answer() if callable(answer) else answer

        return Request(go)

    # -- Drive ---------------------------------------------------------------

    def about(self):
        user = {"user": {"permissionId": self.account}}
        return SimpleNamespace(get=lambda **_: self._answer("about", "", user))

    def comments(self):
        return SimpleNamespace(list=lambda fileId, **_: self._answer(
            "comments", fileId, {"comments": self.said.get(fileId, [])}))  # fmt: skip

    def files(self):
        return SimpleNamespace(
            list=self._list, get=self._get, get_media=self._media,
            create=self._create, update=self._update,
        )  # fmt: skip

    def _list(self, q="", pageSize=1000, pageToken=None, **_):
        def answer():
            wanted = re.search(r"key='([^']+)' and value='([^']+)'", q)
            found = [m for m in self.metas.values() if m["id"] != "root"]
            if wanted:
                key, value = wanted.groups()
                found = [m for m in found if m.get("properties", {}).get(key) == value]
            else:
                found = [m for m in found if m.get("ownedByMe", True)]
            start = int(pageToken or 0)
            page = {"files": found[start : start + 8]}
            if start + 8 < len(found):
                page["nextPageToken"] = str(start + 8)
            return page

        return self._answer("list", "", answer)

    def _get(self, fileId, **_):
        meta = self.metas.get(fileId)
        return self._answer("get", fileId, meta or (http_error(404) and (lambda: self._raise(404))))

    @staticmethod
    def _raise(status):
        raise http_error(status)

    def _media(self, fileId):
        return self._answer("media", fileId, lambda: self.content[fileId])

    def _create(self, body, **_):
        def answer():
            fid = f"made-by-tool-{next(self.ids):04}"
            self.add(fid, body["name"], None, mime=body["mimeType"])
            self.metas[fid]["properties"] = dict(body.get("properties", {}))
            self.metas[fid]["createdTime"] = f"2026-03-0{len(fid) % 9 + 1}T00:00:00Z"
            self._new_book(fid, "Sheet1")
            return self.metas[fid]

        return self._answer("create", "", answer)

    def _update(self, fileId, body, **_):
        def answer():
            meta = self.metas[fileId]
            meta["name"] = body.get("name", meta["name"])
            meta.setdefault("properties", {}).update(body.get("properties", {}))
            return meta

        return self._answer("update", fileId, answer)

    # -- Docs, Slides, Sheets --------------------------------------------------

    def documents(self):
        return SimpleNamespace(
            get=lambda documentId, **_: self._answer(
                "doc", documentId, lambda: self.content[documentId]
            )
        )

    def presentations(self):
        return SimpleNamespace(
            get=lambda presentationId, **_: self._answer(
                "deck", presentationId, lambda: self.content[presentationId]
            )
        )

    def spreadsheets(self):
        values = SimpleNamespace(
            update=self._values_update,
            get=self._values_get,
            clear=self._values_clear,
            batchGet=getattr(self, "_values_batch", None),
        )
        return SimpleNamespace(
            get=self._book, create=self._book_create, batchUpdate=self._batch,
            values=lambda: values,
        )  # fmt: skip

    def _new_book(self, fid, *titles):
        self.grids[fid] = {t: [] for t in titles}
        self.tabs[fid] = {t: n for n, t in enumerate(titles)}

    def _book(self, spreadsheetId, ranges=None, fields="", **_):
        def answer():
            if spreadsheetId in self.grids:  # a report this tool made
                return {
                    "sheets": [
                        {"properties": {"title": t, "sheetId": n,
                                        "gridProperties": {"rowCount": 100, "columnCount": 26}}}
                        for t, n in self.tabs[spreadsheetId].items()
                    ]
                }  # fmt: skip
            book, data = self.content[spreadsheetId]
            if ranges is None:
                return book
            out = []
            for r in ranges:
                title, cells = r.rsplit("!", 1)
                title = title.strip("'").replace("''", "'")
                first, last = (int(re.sub(r"\D", "", part)) for part in cells.split(":"))
                rows = data[title].get("rowData", [])[first - 1 : last]
                part = {"rowData": rows, "startRow": first - 1}
                if self.row_heights:
                    part["rowMetadata"] = data[title].get("rowMetadata", [])[first - 1 : last]
                if "columnMetadata" in data[title]:
                    part["columnMetadata"] = data[title]["columnMetadata"]
                out.append({"properties": {"title": title}, "data": [part]})
            return {"sheets": out}

        return self._answer("book", spreadsheetId, answer)

    def _book_create(self, body, **_):  # how version 0.1 made its report
        def answer():
            fid = f"made-by-tool-{next(self.ids):04}"
            self.add(fid, body["properties"]["title"], None, mime=SHEET)
            self._new_book(fid, "Findings")
            return {"spreadsheetId": fid, "spreadsheetUrl": f"https://example.test/{fid}",
                    "sheets": [{"properties": {"sheetId": 0}}]}  # fmt: skip

        return self._answer("create", "", answer)

    def _values_update(self, spreadsheetId, range, body, valueInputOption, **_):
        def answer():
            assert valueInputOption == "RAW"
            tab, cell = range.split("!")
            start = int(re.sub(r"\D", "", cell)) - 1
            rows = self.grids[spreadsheetId][tab.strip("'")]
            left = ord(cell[0]) - ord("A")
            values = copy.deepcopy(body["values"])
            if left:  # into rows that are there already
                for row, new in zip(rows[start:], values, strict=True):
                    row += [""] * (left + len(new) - len(row))
                    row[left : left + len(new)] = new
            else:
                rows[start : start + len(values)] = values
            return {"updatedRows": len(body["values"])}

        return self._answer("values", spreadsheetId, answer)

    def _values_get(self, spreadsheetId, range, **_):
        tab = range.split("!")[0].strip("'")

        def answer():
            # Like Google, without the empty cells at the end of a row.
            width = 1 if range.endswith(":A") else 26 if "!" in range else None
            rows = [r[:width] for r in self.grids[spreadsheetId][tab]]
            rows = [[str(v) for v in r] for r in rows]  # as a person sees them
            return {"values": [r[: max((n + 1 for n, v in enumerate(r) if v), default=0)]
                               for r in rows]}  # fmt: skip

        return self._answer("values get", spreadsheetId, answer)

    def _values_clear(self, spreadsheetId, range, **_):
        def answer():
            self.grids[spreadsheetId][range.split("!")[0].strip("'")].clear()
            return {}

        return self._answer("clear", spreadsheetId, answer)

    def _batch(self, spreadsheetId, body):
        def answer():
            check_schema(body, "BatchUpdateSpreadsheetRequest")
            self.batches.append(body)
            names = {n: t for t, n in self.tabs.get(spreadsheetId, {}).items()}
            for request in body["requests"]:
                if "updateCells" in request:
                    self._update_cells(self.grids[spreadsheetId], names, request["updateCells"])
                if "addSheet" in request:
                    title = request["addSheet"]["properties"]["title"]
                    self.grids[spreadsheetId][title] = []
                    self.tabs[spreadsheetId][title] = len(self.tabs[spreadsheetId]) + 10
                if "deleteSheet" in request:
                    gone = request["deleteSheet"]["sheetId"]
                    title = next(t for t, n in self.tabs[spreadsheetId].items() if n == gone)
                    del self.grids[spreadsheetId][title], self.tabs[spreadsheetId][title]
            return {}

        return self._answer("batch", spreadsheetId, answer)

    @staticmethod
    def _update_cells(grids, names, request):
        """Only values are kept. What a cell looks like is checked against Google's schema."""
        if request["fields"] != "userEnteredValue":
            return
        at = request["start"]
        for n, row in enumerate(request["rows"], at["rowIndex"]):
            held = grids[names[at["sheetId"]]][n]
            for c, cell in enumerate(row["values"], at["columnIndex"]):
                held += [""] * (c + 1 - len(held))
                (held[c],) = map(str, cell["userEnteredValue"].values())

    @property
    def made(self):
        """Files that exist now because the tool made them."""
        return [m for fid, m in self.metas.items() if fid.startswith("made-by-tool")]


@functools.cache
def schemas():
    """How requests to Google Sheets have to look, from the description that Google publishes
    and that comes with its library."""
    folder = Path(googleapiclient.discovery_cache.__file__).parent
    return json.loads((folder / "documents" / "sheets.v4.json").read_text("utf-8"))["schemas"]


KINDS = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


def check_schema(thing, name):
    """Every key is one that Google knows, with a value of the right kind."""
    known = schemas()[name]["properties"]
    for key, value in thing.items():
        assert key in known, f"{name} has no {key}"
        _check_value(value, known[key], f"{name}.{key}")


def _check_value(value, wanted, where):
    if "$ref" in wanted:
        assert isinstance(value, dict), where
        check_schema(value, wanted["$ref"])
    elif wanted["type"] == "array":
        assert isinstance(value, list), where
        for one in value:
            _check_value(one, wanted["items"], where)
    elif wanted["type"] in KINDS:
        assert isinstance(value, KINDS[wanted["type"]]), (where, value)
        assert value in wanted.get("enum", [value]), (where, value)


def committed(error):
    """An error whose request was carried out all the same: only the reply was lost."""
    error.committed = True
    return error


def sign_in(monkeypatch, home, google):
    """Use this account from now on, the way a new sign-in does."""
    home.mkdir(parents=True, exist_ok=True)
    token = {"token": "made-up", "refresh_token": "made-up", "client_id": "x",
             "client_secret": "x", "scopes": drive.SCOPES}  # fmt: skip
    (home / "token.json").write_text(json.dumps(token), "utf-8")
    monkeypatch.setenv("DRIVENORM_HOME", str(home))
    monkeypatch.setattr(drive, "load_credentials", lambda *_: None)
    monkeypatch.setattr(drive, "build", lambda *_, **__: google)
    monkeypatch.setattr(drive.time, "sleep", lambda _: None)
    return google


def tidy_drive(google, count=14, **odd):
    """``count`` alike documents in one folder. ``odd`` replaces the content of some."""
    notes = google.folder("Notes")
    for n in range(count):
        texts = odd.get(f"d{n}", ("One - two.",))
        google.add(f"document-number-{n:03}", f"Day #{n}", doc_json(*texts), notes)
    return google


def run(capsys, *args):
    """(exit code, everything printed)"""
    code = cli.main([str(a) for a in args])
    said = capsys.readouterr()
    return code, said.out + said.err
