"""The scan and the recorded baseline, kept on this computer only.

``files`` is the Drive as last read. ``baseline`` is a copy made when the
baseline was recorded, so what counts as normal does not drift with each scan.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from drivenorm.facts import FileFacts

# Raise this when a reader starts to collect something new: every file is read again.
FACTS_VERSION = 1


class Store:
    """Holds file names and short snippets, so only its owner can read the file."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        self.db = sqlite3.connect(path)
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS files "
                "(id TEXT PRIMARY KEY, modified TEXT, path TEXT, version INTEGER, facts TEXT)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS baseline (id TEXT PRIMARY KEY, path TEXT, facts TEXT)"
            )
            self.db.execute("CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT)")

    def close(self) -> None:
        self.db.close()

    def is_current(self, file_id: str, modified: str, path: str) -> bool:
        row = self.db.execute(
            "SELECT modified, path, version FROM files WHERE id = ?", (file_id,)
        ).fetchone()
        return row == (modified, path, FACTS_VERSION)

    def save(self, facts: FileFacts) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?)",
                (facts.file_id, facts.modified, facts.path, FACTS_VERSION, facts.to_json()),
            )

    def keep_only(self, ids: Iterable[str]) -> None:
        """Forget files that are no longer in the Drive."""
        gone = {row[0] for row in self.db.execute("SELECT id FROM files")} - set(ids)
        with self.db:
            self.db.executemany("DELETE FROM files WHERE id = ?", [(i,) for i in gone])

    def files(self) -> list[FileFacts]:
        rows = self.db.execute(
            "SELECT facts FROM files WHERE version = ? ORDER BY path, id", (FACTS_VERSION,)
        )
        return [FileFacts.from_json(row[0]) for row in rows]

    def record_baseline(self) -> None:
        with self.db:
            self.db.execute("DELETE FROM baseline")
            self.db.execute("INSERT INTO baseline SELECT id, path, facts FROM files")
            self.db.execute(
                "INSERT OR REPLACE INTO info VALUES ('recorded', ?)", (date.today().isoformat(),)
            )

    def recorded(self) -> str | None:
        """The day the baseline was recorded, or None before the first time."""
        row = self.db.execute("SELECT value FROM info WHERE key = 'recorded'").fetchone()
        return row[0] if row else None

    def baseline(self) -> list[FileFacts]:
        rows = self.db.execute("SELECT facts FROM baseline ORDER BY path, id")
        return [FileFacts.from_json(row[0]) for row in rows]
