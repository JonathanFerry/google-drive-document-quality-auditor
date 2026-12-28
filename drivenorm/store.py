"""The scan and the recorded baseline of one Google account, kept on this computer.

``files`` is the Drive as last listed, with what was read from each file. A file
that changed loses its old facts before it is read again, so nothing out of date
can reach a report. ``baseline`` is a copy made when the baseline was recorded, so
what counts as normal does not drift with each scan.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from drivenorm.facts import FileFacts, Place
from drivenorm.files import private_folder

# Raise this when a reader starts to collect something else: every file is read
# again, and a baseline from another version is refused.
FACTS_VERSION = 7
# Raise this when the facts stay the same and only more is known of where they are: every file
# is read again, and what was learned stays good.
PLACES_VERSION = 1
SCHEMA_VERSION = 3

FILES_TABLE = (
    "CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, name TEXT, path TEXT, format TEXT, "
    "url TEXT, modified TEXT, settings TEXT, status TEXT, detail TEXT, scanned_at TEXT, "
    "facts TEXT, folder_ids TEXT)"
)

COMPLETE, PARTIAL, UNREADABLE, STALE = "complete", "partial", "unreadable", "stale"


DAMAGED = "The saved scan is damaged. Move the folder 'accounts' away and run drivenorm learn"


class StoreError(RuntimeError):
    """The saved scan cannot be used, said in plain words."""


@dataclass(frozen=True)
class FileStatus:
    """What became of one file. ``facts`` is None unless the current version was read."""

    file_id: str
    name: str
    path: str
    format: str
    status: str
    detail: str = ""
    modified: str = ""
    scanned_at: str = ""
    url: str = ""
    folder_ids: tuple[str, ...] = ()
    facts: FileFacts | None = None

    @property
    def ids(self) -> list[str]:
        return [self.file_id, *self.folder_ids]


@dataclass(frozen=True)
class BaselineInfo:
    baseline_id: str
    recorded: str
    files: int
    not_read: int  # files that were in the Drive but could not be counted
    facts_version: int
    max_rows: int = 0  # read from each spreadsheet tab
    left_out: int = 0  # files that were taken out since, because they left your My Drive
    origin: str = ""  # its ID when it was recorded, if files were taken out since

    @property
    def first_id(self) -> str:
        """The same from one ``learn`` to the next, whatever was taken out in between."""
        return self.origin or self.baseline_id

    @property
    def current(self) -> bool:
        """Were its files read the way this version reads them?"""
        return self.facts_version == FACTS_VERSION


def _loaded(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError as error:
        raise StoreError(DAMAGED) from error


def _facts(raw: str) -> FileFacts:
    try:
        return FileFacts.from_json(raw)
    except (ValueError, TypeError, LookupError, AttributeError) as error:
        raise StoreError(DAMAGED) from error


def _without_links(raw: str) -> str:
    """Links say nothing about what is normal, so they are no part of a baseline or its ID."""
    facts = {k: v for k, v in _loaded(raw).items() if k != "anchors"}
    return json.dumps(facts, ensure_ascii=False)


def _digest(raws: Iterable[str]) -> str:
    """The ID of a baseline: a hash of the facts of exactly the files that are in it."""
    digest = hashlib.sha256(f"{FACTS_VERSION}\n".encode())
    for facts in sorted(map(_loaded, raws), key=lambda facts: str(facts["file_id"])):
        digest.update(json.dumps(facts, sort_keys=True).encode())
    return digest.hexdigest()[:12]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def settings_key(kind: str, max_rows: int) -> str:
    """The settings a file was read with. Only spreadsheets have a row limit."""
    version = f"{FACTS_VERSION}.{PLACES_VERSION}"
    return f"{version}/{max_rows}" if kind == "sheet" else version


def status_of(facts: FileFacts) -> FileStatus:
    return FileStatus(
        facts.file_id, facts.name, facts.path, facts.format, PARTIAL if facts.partial else COMPLETE,
        "; ".join(facts.notes), facts.modified, now(), facts.url,
        tuple(facts.folder_ids), facts,
    )  # fmt: skip


class Store:
    """Holds file names and short snippets, so only its owner can read the file."""

    def __init__(self, path: Path, account: str = "") -> None:
        self.path, self.account = path, account
        self._now: dict[str, Place] = {}  # where files are, by what this run was told
        private_folder(path.parent)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        try:
            self.db = sqlite3.connect(path)
        except sqlite3.Error as error:
            raise StoreError(f"{path} cannot be opened ({error})") from error
        try:
            self._prepare(account)
        except sqlite3.Error as error:
            self.db.close()
            raise StoreError(
                f"{path} is damaged or in use ({error}). If it stays that way, move it away "
                "and run drivenorm learn"
            ) from error
        except BaseException:
            self.db.close()
            raise

    def _prepare(self, account: str) -> None:
        if self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise StoreError(f"{self.path} is damaged. Move it away and run drivenorm learn")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 2, SCHEMA_VERSION):
            raise StoreError(f"{self.path} was made by another version of drivenorm ({version})")
        with self.db:
            # Python only opens a transaction for changes to rows, not to tables.
            self.db.execute("BEGIN IMMEDIATE")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            self.db.execute(FILES_TABLE)
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS baseline (id TEXT PRIMARY KEY, path TEXT, facts TEXT)"
            )
            self.db.execute("CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY)")
            if version == 2:  # every file is read again anyway, because FACTS_VERSION rose
                self.db.execute("DROP TABLE files")
                self.db.execute(FILES_TABLE)
            self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            owner = self._get("account")
            if owner is None:
                self._set("account", account)
        if owner not in (None, account):
            raise StoreError(f"{self.path} belongs to another Google account")

    def close(self) -> None:
        self.db.close()

    def _get(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM info WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO info VALUES (?, ?)", (key, value))

    @contextmanager
    def _alone(self, suffix: str, busy: str) -> Iterator[None]:
        """The system lets go of the lock when a program ends or crashes."""
        lock = sqlite3.connect(self.path.with_suffix(suffix), timeout=0, isolation_level=None)
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as error:
                raise StoreError(f"Another drivenorm {busy}") from error
            yield
        finally:
            lock.close()

    @contextmanager
    def scanning(self) -> Iterator[None]:
        """One scan at a time."""
        with self._alone(".lock", "scan of this Drive is still running"):
            yield

    @contextmanager
    def publishing(self) -> Iterator[None]:
        """One report at a time, or two runs could each find none and make one."""
        with self._alone(".publish.lock", "report is still being saved, so that run is "
                         "still running"):  # fmt: skip
            yield

    # -- the scan --------------------------------------------------------------

    def start(
        self, files: Iterable[dict[str, Any]], key: Callable[[dict[str, Any]], tuple[str, str]]
    ) -> list[dict[str, Any]]:
        """Take over a new file list. Returns the files to read.

        ``key`` gives a file's (format, settings). Facts of files that changed, moved or
        were read with other settings are dropped here, before anything can go wrong.
        """
        todo = []
        files = list(files)
        with self.db:
            known = {
                row[0]: row[1:]
                for row in self.db.execute(
                    "SELECT id, modified, path, settings, folder_ids, status FROM files"
                )
            }
            gone = known.keys() - {f["id"] for f in files}
            self.db.executemany("DELETE FROM files WHERE id = ?", [(i,) for i in gone])
            for f in files:
                fmt, settings = key(f)
                modified = f.get("modifiedTime", "")
                folder_ids = json.dumps(f.get("folder_ids", []))
                old = known.get(f["id"])
                if old and old[4] in (COMPLETE, PARTIAL):
                    if old[:4] == (modified, f["path"], settings, folder_ids):
                        continue
                    status = STALE
                else:
                    status = STALE if old and old[4] == STALE else UNREADABLE
                todo.append(f)
                self.db.execute(
                    "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', NULL, ?)",
                    (f["id"], f["name"], f["path"], fmt, f.get("webViewLink", ""), modified,
                     settings, status, "the scan stopped before this file", folder_ids),
                )  # fmt: skip
        return todo

    def save(self, facts: FileFacts, max_rows: int) -> None:
        s = status_of(facts)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (s.file_id, s.name, s.path, s.format, s.url, s.modified,
                 settings_key(facts.kind, max_rows), s.status, s.detail, s.scanned_at,
                 facts.to_json(), json.dumps(facts.folder_ids)),
            )  # fmt: skip
        self._now[s.file_id] = Place(s.path, s.folder_ids, s.name)

    def fail(self, file_id: str, reason: str) -> None:
        with self.db:
            self.db.execute("UPDATE files SET detail = ? WHERE id = ?", (reason, file_id))

    def forget(self, file_id: str) -> None:
        """A file that is no longer in the Drive."""
        with self.db:
            self.db.execute("DELETE FROM files WHERE id = ?", (file_id,))
        self._now.pop(file_id, None)

    def finish(self, unsupported: Mapping[str, int]) -> None:
        with self.db:
            self._set("unsupported", json.dumps(unsupported))

    @property
    def unsupported(self) -> dict[str, int]:
        """How many files of each other type, such as PDFs, the last finished scan met."""
        found = _loaded(self._get("unsupported") or "{}")
        return found if isinstance(found, dict) else {}  # version 0.2 kept only a number

    def files(self) -> list[FileStatus]:
        rows = self.db.execute(
            "SELECT id, name, path, format, status, detail, modified, scanned_at, url, "
            "folder_ids, facts FROM files ORDER BY path, id"
        )
        return [
            FileStatus(*r[:9], tuple(_loaded(r[9])), _facts(r[10]) if r[10] else None)  # type: ignore[call-arg]
            for r in rows
        ]

    def now_at(self, files: Iterable[Mapping[str, Any]]) -> None:
        """Take over where files are. The table of the last scan stays as it is, so that the
        next one reads the files that moved. What was learned stays as well, but it is noted for
        good that a file of the baseline has moved: see ``moved``."""
        self._now = {f["id"]: Place(f["path"], tuple(f["folder_ids"]), f["name"]) for f in files}
        for fid, raw in self.db.execute("SELECT id, facts FROM baseline").fetchall():
            then, now = _loaded(raw), self._now.get(fid)
            if now and (now.path, [*now.folder_ids]) != (then["path"], then["folder_ids"]):
                with self.db:
                    self._set("moved", "yes")
                return

    @property
    def moved(self) -> bool:
        """Was a file of the baseline ever seen in another place than where it was learned? It
        may be back by now, and what was found in between rested on where it was then."""
        return self._get("moved") is not None

    def places(self) -> dict[str, Place]:
        """Where each file is, as far as this run was told, or else since the last scan."""
        rows = self.db.execute("SELECT id, path, folder_ids, name FROM files")
        return {
            fid: Place(path, tuple(_loaded(ids)), name) for fid, path, ids, name in rows
        } | self._now

    # -- the baseline ------------------------------------------------------------

    def not_read(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM files WHERE facts IS NULL").fetchone()[0])

    def record_baseline(self, max_rows: int = 0) -> BaselineInfo:
        """Make the last scan the baseline, all of it or (after an error) none of it.
        Call it while ``scanning``, so that no other scan can empty the table first."""
        with self.db:
            missing = self.not_read()
            self.db.execute("DELETE FROM baseline")
            read = self.db.execute("SELECT id, path, facts FROM files WHERE facts IS NOT NULL")
            rows = [(fid, path, _without_links(raw)) for fid, path, raw in read]
            self.db.executemany("INSERT INTO baseline VALUES (?, ?, ?)", rows)
            raws = [raw for _, _, raw in rows]
            info = BaselineInfo(_digest(raws), now(), len(raws), missing, FACTS_VERSION, max_rows)
            self._set("baseline", json.dumps(info.__dict__))
        return info

    def baseline_info(self) -> BaselineInfo | None:
        raw = self._get("baseline")
        try:
            return BaselineInfo(**_loaded(raw)) if raw else None
        except TypeError as error:
            raise StoreError(DAMAGED) from error

    def baseline_ids(self) -> set[str]:
        return {row[0] for row in self.db.execute("SELECT id FROM baseline")}

    def learned(self) -> tuple[BaselineInfo | None, list[FileFacts]]:
        """The baseline with what is said about it, both of the same moment. A report names
        the ID, so it is made sure that the ID is the one of these very facts."""
        self.db.execute("BEGIN")  # so that another run cannot change one of the two in between
        try:
            info = self.baseline_info()
            rows = self.db.execute("SELECT id, facts FROM baseline ORDER BY path, id").fetchall()
        finally:
            self.db.rollback()
        if info is None:
            return None, []
        if (info.files, info.baseline_id) != (len(rows), _digest(raw for _, raw in rows)):
            raise StoreError(
                "The saved baseline is not the one that its ID stands for. Run: drivenorm learn "
                "--refresh"
            )
        files = [_facts(raw) for _, raw in rows]
        for facts, (fid, _) in zip(files, rows, strict=True):
            facts.file_id = fid  # a converted file goes on under its new ID
        return info, files

    def leave_out(self, ids: Iterable[str]) -> int:
        """Files that are not the tool's business any more say nothing about what is normal.
        The facts of all others stay as they were learned. Returns how many were taken out."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            held = self.baseline_ids() & set(ids)
            info = self.baseline_info()
            if not held or info is None:
                return 0
            self.db.executemany("DELETE FROM baseline WHERE id = ?", [(i,) for i in held])
            raws = [row[0] for row in self.db.execute("SELECT facts FROM baseline")]
            info = replace(info, baseline_id=_digest(raws), files=len(raws),
                           left_out=info.left_out + len(held), origin=info.first_id)  # fmt: skip
            self._set("baseline", json.dumps(info.__dict__))
        return len(held)

    def follow(self, old: str, new: str) -> None:
        """This tool turned an Office file into a Google file. What was learned from it stays,
        under the ID of the file that took its place."""
        with self.db:
            self.db.execute("UPDATE OR IGNORE baseline SET id = ? WHERE id = ?", (new, old))
            self._set(f"twin {new}", old)

    def twin(self, file_id: str) -> str:
        """The other one of an Office file and the Google file made from it, or ""."""
        return self._get(f"twin {file_id}") or ""

    # -- reports made by this tool -----------------------------------------------

    def add_report(self, file_id: str) -> None:
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO reports VALUES (?)", (file_id,))

    def reports(self) -> set[str]:
        return {row[0] for row in self.db.execute("SELECT id FROM reports")}
