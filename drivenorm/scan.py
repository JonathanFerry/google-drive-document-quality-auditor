"""Read a whole Drive into the store: several files at a time, and safe to interrupt."""

from __future__ import annotations

import sys
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from typing import Any, Literal

from drivenorm.drive import GOOGLE_SHEET, Drive
from drivenorm.facts import FileFacts
from drivenorm.readers.local import Unreadable
from drivenorm.report import printable
from drivenorm.store import Store

# Files read at the same time. Spreadsheets are limited by Google, so they get
# readers of their own and do not hold up the rest.
READERS, SHEET_READERS = 6, 3


def scan(drive: Drive, store: Store, record: Literal["no", "if complete", "yes"] = "no") -> int:
    """Read new and changed files. Returns how many files could not be read.

    ``record`` makes the result the baseline, before another scan can change it.

    An error that every file would meet stops the scan. What was read by then is kept,
    and the next scan goes on from there.
    """
    with store.scanning():
        files = drive.list_files(store.reports())
        store.leave_out(drive.outside)
        todo = store.start(files, drive.key)
        print(f"{len(files):,} files in your Drive, {len(todo):,} new or changed", flush=True)
        if drive.outside:
            print(f"{len(drive.outside):,} files of yours are not in your own My Drive, so they "
                  "are left out", flush=True)  # fmt: skip
        others, sheets = ThreadPoolExecutor(READERS), ThreadPoolExecutor(SHEET_READERS)
        jobs: dict[Future[FileFacts], dict[str, Any]] = {}
        try:
            for f in todo:
                pool = sheets if f["mimeType"] == GOOGLE_SHEET else others
                jobs[pool.submit(drive.read, f)] = f
            for number, job in enumerate(as_completed(list(jobs)), 1):
                f = jobs.pop(job)
                try:
                    store.save(job.result(), drive.max_rows)
                except Unreadable as error:
                    store.fail(f["id"], str(error))
                    print(f"  not read: {printable(str(error))}", file=sys.stderr)
                if number % 25 == 0 or number == len(todo):
                    print(f"  read {number:,} of {len(todo):,}", flush=True)
        finally:  # after an error, start on no other file, but keep what was read by now
            for pool in (others, sheets):
                pool.shutdown(cancel_futures=True)
            for job in jobs:
                if not job.cancelled() and not job.exception():
                    store.save(job.result(), drive.max_rows)
        store.finish(drive.unsupported)
        missed = store.not_read()
        if record == "yes" or (record == "if complete" and not missed):
            store.record_baseline(drive.max_rows)
        return missed
