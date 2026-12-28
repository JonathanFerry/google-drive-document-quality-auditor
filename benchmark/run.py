"""Run drivenorm on the made-up Drives and compare what it reports with the answer key.

    python -m benchmark.run                 the development set
    python -m benchmark.run --check         the same, and fail if a number changed
    python -m benchmark.run --set holdout   the held-out set (see docs/validation.md)
    python -m benchmark.run --save          write the results to benchmark/results

The tool is used from the outside: its command line runs against an in-memory Google
Drive, and its JSON report is read. The unit is one property of one file.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import platform
import random
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from unittest import mock

import drivenorm
from benchmark.corpus import MAX_ROWS, SETS, Drive, build
from benchmark.render import MIME, render
from drivenorm import cli, drive
from tests.support import FakeGoogle, http_error

RESULTS = Path(__file__).parent / "results"
LOCK = Path(__file__).parent / "holdout.lock.json"
# Which of the tool's checks can speak for which property.
CHECKS = {
    "dash": {"dash"}, "quotes": {"quotes"}, "hidden": {"hidden character"},
    "font": {"font", "font of empty cells"}, "size": {"body text size", "text size"},
    "spacing": {"line spacing", "row height"}, "bullets": {"bullet"},
    "color": {"text color", "highlight color", "cell color", "link color"},
    "placeholder": {"placeholder"}, "error": {"error cell"}, "location": {"location"},
    "name": {"name style", "name numbering", "name separator", "dash in name", "name marker",
             "name extension", "name spacing"},
}  # fmt: skip
PROPERTY = {check: name for name, checks in CHECKS.items() for check in checks}
# "You have no other Word files" is true of every Office file here, so it proves nothing.
NOT_SCORED = {"file format"}
NAME_GAPS_NOT_COUNTED = CHECKS["name"] - {"name style", "name numbering"}


@dataclass(frozen=True)
class Unit:
    """One property of one file that was read."""

    drive: str
    files: int
    format: str
    property: str
    deviation: bool  # the answer key
    flagged: bool  # the tool said "to fix" or "to review"
    basis: str  # what the key rests on: "your rule" or "baseline"
    said_basis: str
    note: str  # how the mistake looks, or why it is none
    disclosed: bool  # the report says so for this file: not judged, or not read in full


def fingerprint(drives: Iterable[Drive]) -> str:
    """Of the files and the answer key together."""

    def plain(value: Any) -> Any:
        return sorted(value) if isinstance(value, set) else value

    data = json.dumps([asdict(d) for d in drives], sort_keys=True, default=plain)
    return hashlib.sha256(data.encode()).hexdigest()


def run_tool(d: Drive, order: Callable[[list[Any]], None] = lambda _: None, *,
             row_heights: bool = False, prepare: Callable[[Any], None] = lambda _: None,
             more: Iterable[str] = ()) -> dict[str, Any]:  # fmt: skip
    """The tool's JSON report on one made-up Drive.

    ``row_heights``: when these two sets were first measured, the stand-in for Google left
    out the row heights of Google Sheets, so a wrong height there counts as missed. That is
    kept, because repairing it would change results that were published and, for the
    held-out set, measured only once.
    """
    google = FakeGoogle(d.spec.name)
    google.row_heights = row_heights
    files = list(d.files)
    order(files)
    for f in files:
        folder = f"folder-{f.folder}"
        if folder not in google.metas:
            google.folder(f.folder)
        google.add(f.id, f.name, render(f), folder, MIME[f.format])
        if f.unread:
            google.fail["doc", f.id] = google.fail["deck", f.id] = http_error(500)
            google.fail["book", f.id] = google.fail["media", f.id] = http_error(403)
    prepare(google)
    with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as patches:
        home, out = Path(folder), Path(folder) / "report.json"
        token = {"token": "made-up", "scopes": drive.SCOPES}
        (home / "token.json").write_text(json.dumps(token), "utf-8")
        (home / "rules.toml").write_text(d.rules, "utf-8")
        for patch in (
            mock.patch.dict("os.environ", {"DRIVENORM_HOME": folder}),
            mock.patch.object(drive, "load_credentials", lambda *_: None),
            mock.patch.object(drive, "build", lambda *_, **__: google),
            mock.patch.object(drive.time, "sleep", lambda _: None),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            patches.enter_context(patch)
        code = cli.main(["check", "--all", "--max-rows", str(MAX_ROWS), "--json", str(out), *more])
        report: dict[str, Any] = json.loads(out.read_text("utf-8"))
    assert code == (1 if any(f.unread for f in d.files) else 0), (d.spec.name, code)
    return report


def score(d: Drive, report: dict[str, Any]) -> tuple[list[Unit], Counter[str]]:
    said: dict[tuple[str, str], str] = {}
    rest: Counter[str] = Counter()
    known = {f.id: f for f in d.files}
    for finding in report["findings"]:
        check = finding["feature"]
        if finding["level"] == "info" or check in NOT_SCORED:
            continue
        key = (finding["file_id"], PROPERTY.get(check, check))
        said[key] = finding["basis"]
        if key[1] not in known[key[0]].shows:
            rest["flags outside the key"] += 1  # nothing of the kind is in the file
    # What the report says about this one file: "dash: em dash: too common to be unusual".
    gaps = {
        (f["file_id"], PROPERTY.get(check, ""))
        for f in report["files"]
        for text in f["not_judged"]
        # The mistakes planted in names are about their numbering, so other gaps do not count.
        if (check := text.split(":")[0].split(",")[0]) not in NAME_GAPS_NOT_COUNTED
    }
    statuses = {f["file_id"]: f["status"] for f in report["files"]}
    units = []
    for f in d.files:
        if f.unread:
            rest["unread files"] += 1
            rest["unread files disclosed"] += statuses[f.id] == "unreadable"
            rest["deviations in unread files"] += len(f.planted.keys() & f.shows)
            continue
        too_long = f.kind == "sheet" and len(f.paragraphs) > MAX_ROWS
        rest["files read in part"] += too_long
        rest["files read in part disclosed"] += statuses[f.id] == ("partial" if too_long else "")
        for name in sorted(f.shows):
            basis = "your rule" if name == "quotes" and d.spec.rule else "baseline"
            note = f.planted.get(name) or f.exceptions.get(name, "")
            units.append(
                Unit(d.spec.name, d.spec.files, f.format, name, name in f.planted,
                     (f.id, name) in said, basis, said.get((f.id, name), ""), note,
                     (f.id, name) in gaps or (too_long and name not in ("name", "location")))
            )  # fmt: skip
    return units, rest


def rates(units: Iterable[Unit]) -> dict[str, Any]:
    """The four counts, and shares that are None when there is nothing to divide by."""
    n = Counter((u.deviation, u.flagged) for u in units)
    tp, fn, fp, tn = n[True, True], n[True, False], n[False, True], n[False, False]

    def part(a: int, b: int) -> float | None:
        return round(a / b, 4) if b else None

    return {
        "units": tp + fn + fp + tn, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": part(tp, tp + fp), "recall": part(tp, tp + fn),
        "f1": part(2 * tp, 2 * tp + fp + fn),
        "false positive rate": part(fp, fp + tn), "false negative rate": part(fn, fn + tp),
    }  # fmt: skip


def interval(units: list[Unit], what: str, rounds: int = 2000) -> list[float]:
    """95%, by drawing whole Drives. The files of one Drive share a baseline, so treating
    every unit as independent would claim too much certainty."""
    by_drive: dict[str, Counter[tuple[bool, bool]]] = defaultdict(Counter)
    for u in units:
        by_drive[u.drive][u.deviation, u.flagged] += 1
    drives, rng, values = list(by_drive.values()), random.Random(7), []
    for _ in range(rounds):
        n: Counter[tuple[bool, bool]] = Counter()
        for counts in rng.choices(drives, k=len(drives)):
            n.update(counts)
        tp = n[True, True]
        total = tp + (n[False, True] if what == "precision" else n[True, False])
        if total:
            values.append(tp / total)
    values.sort()
    return [round(values[int(len(values) * q)], 4) for q in (0.025, 0.975)]


def measure(which: str) -> dict[str, Any]:
    drives = build(which)
    units: list[Unit] = []
    rest: Counter[str] = Counter()
    same = []
    for n, d in enumerate(drives):
        report = run_tool(d)
        found, more = score(d, report)
        units += found
        rest += more
        if n % 3 == 0:  # again, with the files listed in another order
            again = run_tool(d, random.Random(n).shuffle)
            same.append(report["findings"] == again["findings"])

    def by(key: Callable[[Unit], str]) -> dict[str, Any]:
        groups: dict[str, list[Unit]] = defaultdict(list)
        for u in units:
            groups[key(u)].append(u)
        return {k: rates(v) for k, v in sorted(groups.items())}

    flagged = [u for u in units if u.deviation and u.flagged]
    return {
        "set": which,
        "corpus": fingerprint(drives),
        "drives": len(drives),
        "files": sum(len(d.files) for d in drives),
        "all": rates(units) | {
            "precision interval": interval(units, "precision"),
            "recall interval": interval(units, "recall"),
        },
        "basis stated correctly": [sum(u.basis == u.said_basis for u in flagged), len(flagged)],
        "same findings in another file order": [sum(same), len(same)],
        "completeness": {k: rest[k] for k in (
            "unread files", "unread files disclosed", "deviations in unread files",
            "files read in part", "files read in part disclosed", "flags outside the key")},
        "missed": {
            "in all": sum(u.deviation and not u.flagged for u in units),
            "listed as not judged for that file": sum(
                u.deviation and not u.flagged and u.disclosed for u in units
            ),
        },
        # For comparison: listing everything as "not judged" would disclose every miss too.
        "listed as not judged, of all without a deviation": [
            sum(u.disclosed for u in units if not u.deviation),
            sum(not u.deviation for u in units),
        ],
        "by basis": by(lambda u: u.basis),
        "by property": by(lambda u: u.property),
        "by format": by(lambda u: u.format),
        "by files in the Drive": by(lambda u: _size(u.files)),
        "by Drive": by(lambda u: u.drive),
        "found, by how the mistake looks": _count(u for u in units if u.deviation),
        "flagged, though on purpose": _count(u for u in units if not u.deviation and u.note),
        "flagged for no reason": sum(u.flagged and not u.deviation and not u.note for u in units),
    }  # fmt: skip


def _size(files: int) -> str:
    return "1. under 12" if files < 12 else "2. 12 to 29" if files < 30 else "3. 30 or more"


def _count(units: Iterable[Unit]) -> dict[str, Any]:
    total: Counter[str] = Counter()
    flagged: Counter[str] = Counter()
    for u in units:
        total[u.note] += 1
        flagged[u.note] += u.flagged
    return {k: {"cases": total[k], "flagged": flagged[k]} for k in sorted(total)}


def show(result: dict[str, Any]) -> str:
    def shown(share: float | None) -> str:
        return "    -" if share is None else f"{share:5.1%}"

    lines = [f"{result['set']}: {result['drives']} Drives, {result['files']} files"]
    for title in ("all", "by basis", "by property", "by format", "by files in the Drive"):
        groups = {"all": result["all"]} if title == "all" else result[title]
        lines += ["", f"{title:<24}  units   tp   fp   fn  precision  recall     f1"]
        lines += [
            f"  {name:<22}  {r['units']:5} {r['tp']:4} {r['fp']:4} {r['fn']:4}"
            f"      {shown(r['precision'])}   {shown(r['recall'])}  {shown(r['f1'])}"
            for name, r in groups.items()
        ]
    for title in ("found, by how the mistake looks", "flagged, though on purpose"):
        lines += ["", title]
        for name, n in result[title].items():
            lines.append(f"  {name:<34} {n['flagged']:4} of {n['cases']:4} flagged")
    missed = result["missed"]
    lines += ["", *(f"missed {k}: {n}" for k, n in missed.items())]
    lines += ["", f"flagged for no reason: {result['flagged for no reason']}"]
    for name in ("basis stated correctly", "same findings in another file order",
                 "listed as not judged, of all without a deviation"):  # fmt: skip
        lines.append(f"{name}: {result[name][0]} of {result[name][1]}")
    lines += [f"{name}: {n}" for name, n in result["completeness"].items()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Measure drivenorm on made-up Drives.")
    p.add_argument("--set", choices=list(SETS), default="development")
    p.add_argument("--save", action="store_true", help="write the results")
    p.add_argument("--check", action="store_true", help="fail if a saved number changed")
    args = p.parse_args(argv)
    if args.set == "holdout":
        locked = json.loads(LOCK.read_text("utf-8"))["corpus"]
        if fingerprint(build("holdout")) != locked:
            print("The held-out set changed after it was locked", file=sys.stderr)
            return 1
    start = time.perf_counter()
    result = measure(args.set)
    seconds = time.perf_counter() - start
    print(show(result))
    print(f"\n{seconds:.1f} seconds, {_peak_memory()} MB at most")
    path = RESULTS / f"{args.set}.json"
    if args.save:
        run = {"seconds": round(seconds, 1), "peak memory in MB": _peak_memory(),
               "python": platform.python_version(), "system": platform.system(),
               "drivenorm": drivenorm.__version__}  # fmt: skip
        path.write_text(json.dumps(result | {"run": run}, indent=1) + "\n", "utf-8")
    if args.check:
        saved = json.loads(path.read_text("utf-8"))
        del saved["run"]
        if json.loads(json.dumps(result)) != saved:
            print(f"The results differ from {path.name}", file=sys.stderr)
            return 1
        print(f"The same as {path.name}")
    return 0


def _peak_memory() -> int | None:
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1 << 20 if sys.platform == "darwin" else 1 << 10))


if __name__ == "__main__":
    sys.exit(main())
