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
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from drivenorm.facts import FileFacts
from drivenorm.files import private_folder

# Raise this when a reader starts to collect something else: every file is read
# again, and a baseline from another version is refused.
FACTS_VERSION = 3
SCHEMA_VERSION = 2

COMPLETE, PARTIAL, UNREADABLE, STALE = "complete", "partial", "unreadable", "stale"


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
    facts: FileFacts | None = None


@dataclass(frozen=True)
class BaselineInfo:
    baseline_id: str
    recorded: str
    files: int
    not_read: int  # files that were in the Drive but could not be counted
    facts_version: int
    max_rows: int = 0  # read from each spreadsheet tab

    @property
    def current(self) -> bool:
        """Were its files read the way this version reads them?"""
        return self.facts_version == FACTS_VERSION


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def settings_key(kind: str, max_rows: int) -> str:
    """The settings a file was read with. Only spreadsheets have a row limit."""
    return f"{FACTS_VERSION}/{max_rows}" if kind == "sheet" else str(FACTS_VERSION)


def status_of(facts: FileFacts) -> FileStatus:
    return FileStatus(
        facts.file_id, facts.name, facts.path, facts.format, PARTIAL if facts.partial else COMPLETE,
        "; ".join(facts.notes), facts.modified, now(), facts.url, facts,
    )  # fmt: skip


class Store:
    """Holds file names and short snippets, so only its owner can read the file."""

    def __init__(self, path: Path, account: str = "") -> None:
        self.path = path
        private_folder(path.parent)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        try:
            self.db = sqlite3.connect(path)
            self._prepare(account)
        except sqlite3.DatabaseError as error:
            self.db.close()
            raise StoreError(
                f"{path} is damaged or in use ({error}). If it stays that way, move it away "
                "and run drivenorm learn"
            ) from error
        except StoreError:
            self.db.close()
            raise

    def _prepare(self, account: str) -> None:
        if self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise StoreError(f"{self.path} is damaged. Move it away and run drivenorm learn")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, SCHEMA_VERSION):
            raise StoreError(f"{self.path} was made by another version of drivenorm ({version})")
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, name TEXT, path TEXT, "
                "format TEXT, url TEXT, modified TEXT, settings TEXT, status TEXT, detail TEXT, "
                "scanned_at TEXT, facts TEXT)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS baseline (id TEXT PRIMARY KEY, path TEXT, facts TEXT)"
            )
            self.db.execute("CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY)")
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
    def scanning(self) -> Iterator[None]:
        """One scan at a time. The system lets go of the lock when a program ends or crashes."""
        lock = sqlite3.connect(self.path.with_suffix(".lock"), timeout=0, isolation_level=None)
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as error:
                raise StoreError("Another drivenorm scan of this Drive is still running") from error
            yield
        finally:
            lock.close()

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
                for row in self.db.execute("SELECT id, modified, path, settings, status FROM files")
            }
            gone = known.keys() - {f["id"] for f in files}
            self.db.executemany("DELETE FROM files WHERE id = ?", [(i,) for i in gone])
            for f in files:
                fmt, settings = key(f)
                modified = f.get("modifiedTime", "")
                old = known.get(f["id"])
                if old and old[3] in (COMPLETE, PARTIAL):
                    if old[:3] == (modified, f["path"], settings):
                        continue
                    status = STALE
                else:
                    status = STALE if old and old[3] == STALE else UNREADABLE
                todo.append(f)
                self.db.execute(
                    "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', NULL)",
                    (f["id"], f["name"], f["path"], fmt, f.get("webViewLink", ""), modified,
                     settings, status, "the scan stopped before this file"),
                )  # fmt: skip
        return todo

    def save(self, facts: FileFacts, max_rows: int) -> None:
        s = status_of(facts)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (s.file_id, s.name, s.path, s.format, s.url, s.modified,
                 settings_key(facts.kind, max_rows), s.status, s.detail, s.scanned_at,
                 facts.to_json()),
            )  # fmt: skip

    def fail(self, file_id: str, reason: str) -> None:
        with self.db:
            self.db.execute("UPDATE files SET detail = ? WHERE id = ?", (reason, file_id))

    def finish(self, unsupported: int) -> None:
        with self.db:
            self._set("unsupported", str(unsupported))

    @property
    def unsupported(self) -> int:
        """Files of other types, such as PDFs and photos, in the last finished scan."""
        return int(self._get("unsupported") or 0)

    def files(self) -> list[FileStatus]:
        rows = self.db.execute(
            "SELECT id, name, path, format, status, detail, modified, scanned_at, url, facts "
            "FROM files ORDER BY path, id"
        )
        return [
            replace(FileStatus(*row[:9]), facts=FileFacts.from_json(row[9]) if row[9] else None)
            for row in rows
        ]

    def paths(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT id, path FROM files"))

    # -- the baseline ------------------------------------------------------------

    def not_read(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM files WHERE facts IS NULL").fetchone()[0])

    def record_baseline(self, max_rows: int = 0) -> BaselineInfo:
        """Make the last scan the baseline, all of it or (after an error) none of it.
        Call it while ``scanning``, so that no other scan can empty the table first."""
        digest = hashlib.sha256(f"{FACTS_VERSION}\n".encode())
        with self.db:
            missing = self.not_read()
            self.db.execute("DELETE FROM baseline")
            self.db.execute(
                "INSERT INTO baseline SELECT id, path, facts FROM files WHERE facts IS NOT NULL"
            )
            count = 0
            for (raw,) in self.db.execute("SELECT facts FROM baseline ORDER BY id"):
                digest.update(json.dumps(json.loads(raw), sort_keys=True).encode())
                count += 1
            info = BaselineInfo(digest.hexdigest()[:12], now(), count, missing,
                                FACTS_VERSION, max_rows)  # fmt: skip
            self._set("baseline", json.dumps(info.__dict__))
        return info

    def baseline_info(self) -> BaselineInfo | None:
        raw = self._get("baseline")
        return BaselineInfo(**json.loads(raw)) if raw else None

    def baseline(self) -> list[FileFacts]:
        rows = self.db.execute("SELECT facts FROM baseline ORDER BY path, id")
        return [FileFacts.from_json(row[0]) for row in rows]

    # -- reports made by this tool -----------------------------------------------

    def add_report(self, file_id: str) -> None:
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO reports VALUES (?)", (file_id,))

    def reports(self) -> set[str]:
        return {row[0] for row in self.db.execute("SELECT id FROM reports")}
