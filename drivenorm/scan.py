"""Read a whole Drive into the store: several files at a time, and safe to interrupt."""

from __future__ import annotations

import sys
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from typing import Any, Literal

from drivenorm.drive import GOOGLE_SHEET, Drive, OutOfScope
from drivenorm.facts import FileFacts
from drivenorm.readers.local import Unreadable
from drivenorm.report import printable
from drivenorm.store import Store

# Files read at the same time. Spreadsheets are limited by Google, so they get
# readers of their own and do not hold up the rest.
READERS, SHEET_READERS = 6, 3


def listed(drive: Drive, store: Store) -> list[dict[str, Any]]:
    """The files of the Drive as it is now. What was learned from a file that is not among them
    is forgotten, once it is certain that the file left the person's own My Drive. It may have
    another owner, be somewhere else, in the trash or gone. An error stops this, and then the
    baseline stays whole and nothing is compared with it.

    The others may have moved, so the store takes over where each of them is."""
    files = drive.list_files(store.reports())
    missing = store.baseline_ids() - {f["id"] for f in files}
    unsure = sorted(missing - drive.outside)
    with ThreadPoolExecutor(READERS) as pool:
        found = dict(zip(unsure, pool.map(drive.whereabouts, unsure), strict=True))
    lost = {fid for fid, meta in found.items() if meta is None}
    here = {f["id"] for f in files}
    for fid in lost:  # of an Office file and its Google file, the person may keep either
        if store.twin(fid) in here:
            store.follow(fid, store.twin(fid))
    taken = store.leave_out(lost | (missing & drive.outside))
    store.now_at([*files, *(meta for meta in found.values() if meta)])
    if taken:
        print(f"{taken:,} files of your baseline are no longer in your own My Drive, so what was "
              "learned from them does not count any more", flush=True)  # fmt: skip
    return files


def refresh_scope(drive: Drive, store: Store) -> None:
    """For what uses the baseline without a scan. No file is read."""
    if store.baseline_ids():
        with store.scanning():
            listed(drive, store)


def scan(drive: Drive, store: Store, record: Literal["no", "if complete", "yes"] = "no") -> int:
    """Read new and changed files. Returns how many files could not be read.

    ``record`` makes the result the baseline, before another scan can change it.

    An error that every file would meet stops the scan. What was read by then is kept,
    and the next scan goes on from there.
    """
    with store.scanning():
        files = listed(drive, store)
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
                except OutOfScope as error:  # while it waited for its turn
                    store.forget(f["id"])
                    store.leave_out([f["id"]])
                    drive.outside.add(f["id"])
                    print(f"  left out: {printable(str(error))}", file=sys.stderr)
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
