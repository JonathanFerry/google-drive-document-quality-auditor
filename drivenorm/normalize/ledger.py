"""What was proposed, decided and done, kept on this computer for one Google account.

The review Sheet is only a form to fill in. What a change is, and whether it may be made,
is read from here. When a review is finished its texts are removed, and what stays is a
short record: which file, which kind of change, when, and with which outcome.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from drivenorm.files import private_folder
from drivenorm.normalize.models import Edit
from drivenorm.normalize.proposal import PENDING, SENT, Item, Proposal
from drivenorm.store import StoreError, now

VERSION = 2
MAKING, OPEN, CLOSING, CLOSED, DROPPED = "making", "open", "closing", "closed", "given up"
TABLES = """
CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, created TEXT, state TEXT, title TEXT,
    sheet_id TEXT, link TEXT, scope TEXT, policy TEXT, closed TEXT);
CREATE TABLE IF NOT EXISTS items (review TEXT, id TEXT, n INTEGER, batch INTEGER, file_id TEXT,
    proposal TEXT, edits TEXT, state TEXT, expected TEXT, decision TEXT, outcome TEXT,
    detail TEXT, updated TEXT, PRIMARY KEY (review, id));
CREATE TABLE IF NOT EXISTS rejections (id TEXT PRIMARY KEY, created TEXT, file_id TEXT, name TEXT,
    said TEXT);
CREATE TABLE IF NOT EXISTS conversions (item TEXT PRIMARY KEY, source TEXT, made TEXT, state TEXT,
    content TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS record (n INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, review TEXT,
    item TEXT, file_id TEXT, name TEXT, what TEXT, outcome TEXT);
"""


@dataclass(frozen=True)
class Review:
    id: str
    created: str
    state: str
    title: str
    sheet_id: str
    link: str
    scope: str
    policy: str  # fingerprint of the rules and the baseline
    closed: str = ""


@dataclass(frozen=True)
class Conversion:
    item: str
    source: str
    made: str  # the ID of the Google file
    # "staged", "verified", "trashing" (the Office file is being put away) or "finished"
    state: str
    content: str = ""  # stands for the Google file, and what its formulas gave, when verified


class Ledger:
    def __init__(self, path: Path, account: str) -> None:
        self.path = path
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
                f"{path} is damaged or in use ({error}). It holds your decisions and rejections, "
                "so do not delete it: try again, or put back a copy from a backup"
            ) from error
        except BaseException:
            self.db.close()
            raise

    def _prepare(self, account: str) -> None:
        if self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("its contents are damaged")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1, VERSION):
            raise StoreError(f"{self.path} was made by another version of drivenorm ({version})")
        if version == 1 and self.review():  # its Sheet has other columns
            raise StoreError("A review of drivenorm 0.4 is still open. Finish it with that "
                             "version, or give it up there")  # fmt: skip
        self.db.execute("PRAGMA synchronous = FULL")
        self.db.execute("PRAGMA secure_delete = ON")  # what is forgotten leaves the file
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for statement in TABLES.split(";"):
                self.db.execute(statement)
            self.db.execute(f"PRAGMA user_version = {VERSION}")
            self.db.execute("INSERT OR IGNORE INTO info VALUES ('account', ?)", (account,))
            (owner,) = self.db.execute("SELECT value FROM info WHERE key = 'account'").fetchone()
        if owner != account:
            raise StoreError(f"{self.path} belongs to another Google account")

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def working(self) -> Iterator[None]:
        """One run at a time makes proposals or applies them."""
        lock = sqlite3.connect(self.path.with_suffix(".lock"), timeout=0, isolation_level=None)
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as error:
                raise StoreError("Another drivenorm review or apply is still running") from error
            yield
        finally:
            lock.close()

    # -- reviews ------------------------------------------------------------------------

    def start(self, review: Review, items: Iterable[Item]) -> None:
        with self.db:
            self.db.execute("INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            tuple(review.__dict__.values()))  # fmt: skip
            self._add(review.id, items)

    def _add(self, review: str, items: Iterable[Item]) -> None:
        (n,) = self.db.execute(
            "SELECT COALESCE(MAX(n), 0) FROM items WHERE review = ?", (review,)
        ).fetchone()
        for i in items:
            n += 1
            p = i.proposal
            self.db.execute(
                "INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, '', ?)",
                (review, i.id, n, i.batch, p.file_id, p.to_json(), json.dumps(p.edits), p.state,
                 PENDING, now()),
            )  # fmt: skip

    def renew(self, review: str, old: Iterable[Item], new: Iterable[Item]) -> None:
        """Newer proposals take the place of old ones, all at once or not at all."""
        with self.db:
            for item in old:
                self._save(review, item)
            self._add(review, new)

    def update(self, review: Review, **values: str) -> Review:
        with self.db:
            for key, value in values.items():
                self.db.execute(f"UPDATE reviews SET {key} = ? WHERE id = ?", (value, review.id))
        return replace(review, **values)

    def review(self) -> Review | None:
        """The one that is not finished. There is one at a time."""
        row = self.db.execute(
            "SELECT * FROM reviews WHERE state IN (?, ?, ?) ORDER BY created DESC LIMIT 1",
            (MAKING, OPEN, CLOSING),
        ).fetchone()
        return Review(*row) if row else None

    def reviews(self) -> list[Review]:
        return [Review(*r) for r in self.db.execute("SELECT * FROM reviews ORDER BY created")]

    def items(self, review: str) -> list[Item]:
        rows = self.db.execute(
            "SELECT proposal, batch, decision, outcome, detail, edits, state, expected "
            "FROM items WHERE review = ? ORDER BY n", (review,)
        )  # fmt: skip
        try:
            return [
                Item(Proposal.from_json(p), batch, decision, outcome, detail,
                     tuple(Edit(*e) for e in json.loads(edits)), state, expected)
                for p, batch, decision, outcome, detail, edits, state, expected in rows
            ]  # fmt: skip
        except (ValueError, TypeError, KeyError) as error:
            raise StoreError(f"{self.path} is damaged, so nothing is changed") from error

    def save(self, review: str, *items: Item) -> None:
        with self.db:
            for item in items:
                self._save(review, item)

    def _save(self, review: str, i: Item) -> None:
        old = self.db.execute(
            "SELECT outcome FROM items WHERE review = ? AND id = ?", (review, i.id)
        ).fetchone()
        self.db.execute(
            "UPDATE items SET decision = ?, outcome = ?, detail = ?, edits = ?, state = ?, "
            "expected = ?, updated = ? WHERE review = ? AND id = ?",
            (i.decision, i.outcome, i.detail, json.dumps(i.edits), i.state, i.expected, now(),
             review, i.id),
        )  # fmt: skip
        if old and old[0] != i.outcome and i.outcome not in (PENDING, SENT):
            p = i.proposal
            self.db.execute(
                "INSERT INTO record (time, review, item, file_id, name, what, outcome) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (now(), review, i.id, p.file_id, p.name, p.change, i.outcome),
            )

    def finish(self, review: Review, state: str = CLOSED) -> None:
        """Keep the record and forget the texts, both at once."""
        with self.db:
            self.db.execute(
                "UPDATE items SET proposal = '', edits = '[]' WHERE review = ?", (review.id,)
            )
            self.db.execute(
                "UPDATE reviews SET state = ?, closed = ? WHERE id = ?", (state, now(), review.id)
            )

    def records(self) -> list[tuple[str, ...]]:
        return self.db.execute(
            "SELECT time, review, item, file_id, name, what, outcome FROM record ORDER BY n"
        ).fetchall()

    # -- rejections ---------------------------------------------------------------------

    def reject(self, proposal: Proposal) -> None:
        said = f"{proposal.change} ({proposal.where})" if proposal.where else proposal.change
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO rejections VALUES (?, ?, ?, ?, ?)",
                (proposal.rejection, now(), proposal.file_id, proposal.name, said),
            )

    def rejections(self) -> list[tuple[str, str, str, str, str]]:
        """(ID, when, file ID, file name, what)"""
        return self.db.execute("SELECT * FROM rejections ORDER BY name, said, id").fetchall()

    def allow_again(self, *ids: str) -> int:
        """Forget these rejections, so that the changes can be proposed again."""
        with self.db:
            return sum(
                self.db.execute("DELETE FROM rejections WHERE id = ?", (i,)).rowcount for i in ids
            )

    # -- conversions --------------------------------------------------------------------

    def conversion(self, item: str) -> Conversion | None:
        row = self.db.execute(
            "SELECT item, source, made, state, content FROM conversions WHERE item = ?", (item,)
        ).fetchone()
        return Conversion(*row) if row else None

    def conversions(self) -> list[Conversion]:
        rows: list[Any] = self.db.execute(
            "SELECT item, source, made, state, content FROM conversions ORDER BY updated"
        ).fetchall()
        return [Conversion(*r) for r in rows]

    def set_conversion(self, c: Conversion) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO conversions VALUES (?, ?, ?, ?, ?, ?)",
                            (*c.__dict__.values(), now()))  # fmt: skip

    def drop_conversion(self, item: str, review: str, what: str) -> None:
        """It is over without a result. Both IDs stay in the record."""
        c = self.conversion(item)
        if c is None:
            return
        self.forget_conversion(item)
        self.note_copy(c, review, what)

    def forget_conversion(self, item: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM conversions WHERE item = ?", (item,))

    def note_copy(self, c: Conversion, review: str, what: str) -> None:
        """What became of a converted file. Also for one that Google made without this
        program getting to know it at the time."""
        with self.db:
            self.db.execute(
                "INSERT INTO record (time, review, item, file_id, name, what, outcome) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (now(), review, c.item, c.source, f"Office file {c.source}",
                 f"converted file {c.made}", what),
            )  # fmt: skip
