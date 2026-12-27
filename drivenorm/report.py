"""An audit as text, CSV or rows for a spreadsheet, and the baseline in plain words."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from drivenorm.audit import LIMITS, STATUSES, Audit
from drivenorm.baseline import Baseline
from drivenorm.compare import KIND_NAMES, Finding, percent
from drivenorm.features import CHECKS, FEATURES, FOLDER, PRESENCE
from drivenorm.files import write_private
from drivenorm.store import PARTIAL, STALE, UNREADABLE, BaselineInfo

COLUMNS = ["Level", "File", "Folder", "What", "Found", "Evidence", "Suggestion", "Judged by",
           "First place", "Example", "Link", "Finding ID", "File ID", "Modified"]  # fmt: skip
RUN_COLUMNS = ["Report", "Created", "Every file checked", "Baseline", "Rules", "Version"]
FILE_COLUMNS = ["Status", "File", "Folder", "Type", "Detail", "Modified", "Read", "Link", "File ID"]
COVERAGE_COLUMNS = ["Coverage", "File", "Folder", *CHECKS, "Link", "File ID"]
UNSEEN = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufffe\uffff]")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00")
SHOWN = 10  # common habits listed in the terminal
# Characters that a terminal obeys, and marks that make text read in another order.
CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]")


def row(f: Finding) -> list[str]:
    return [f.level, f.name, f.folder, f.feature, f.found, f.evidence, f.advice, f.basis, f.where,
            f.snippet, f.url, f.finding_id, f.file_id, f.modified]  # fmt: skip


def summary(audit: Audit) -> str:
    levels = Counter(f.level for f in audit.findings)
    flagged = len({f.file_id for f in audit.findings if f.level != "info"})
    n = audit.checked
    lines = [
        f"{n:,} file{'' if n == 1 else 's'} checked, {flagged:,} with differences: "
        f"{levels['fix']:,} to fix, {levels['review']:,} to review"
    ]
    counts = audit.statuses
    if audit.missed:
        gaps = " and ".join(f"{counts[s]:,} {s}" for s in (STALE, UNREADABLE) if s in counts)
        lines.append(f"INCOMPLETE: {gaps} (not checked)")
    if PARTIAL in counts:
        lines.append(f"{counts[PARTIAL]:,} read only in part")
    if "exempt" in counts:
        lines.append(f"{counts['exempt']:,} exempt by your rules")
    if audit.unsupported:
        n = sum(audit.unsupported.values())
        lines.append(f"{n:,} of other types, such as PDFs, are not checked")
    if audit.baseline and audit.baseline.not_read:
        lines.append(f"The baseline misses {audit.baseline.not_read:,} files that were not read")
    if audit.unjudged:
        lines.append("Not judged (too few files, or no clear habit):")
        lines += [f"  {KIND_NAMES[k]}: {', '.join(v)}" for k, v in audit.unjudged.items()]
    shared = sum(map(len, audit.common.values()))
    if shared:
        lines.append(f"{shared:,} habits differ from the norm but are too common to report:")
        listed = [f"  {KIND_NAMES[k]}: {v}" for k, vs in audit.common.items() for v in vs]
        lines += listed[:SHOWN]
        if shared > SHOWN:
            lines.append(f"  … and {shared - SHOWN:,} more; --json and --sheet list them all")
    if audit.idle:
        more = f" and {len(audit.idle) - SHOWN:,} more" if len(audit.idle) > SHOWN else ""
        lines.append(
            f"{len(audit.idle):,} of your rules fit no file: {', '.join(audit.idle[:SHOWN])}{more}"
        )
    lines += audit.ambiguous
    base = f"baseline {audit.baseline.baseline_id}" if audit.baseline else "no baseline"
    lines.append(f"Report {audit.report_id} · {base} · rules {audit.rules}")
    return "\n".join(printable(line) for line in lines)


def to_text(findings: Sequence[Finding]) -> str:
    lines: list[str] = []
    current = None
    for f in findings:
        if (f.folder, f.name, f.file_id) != current:
            current = (f.folder, f.name, f.file_id)
            lines += ["", f"{f.folder}/{f.name}" if f.folder else f.name]
        lines.append(f"  [{f.level}] {f.feature}: {f.found}")
        if f.evidence:
            lines.append(f"      why: {f.evidence}")
        if f.where and f.where != "file name":
            lines.append(f"      where: {f.where}" + (f"  “{f.snippet}”" if f.snippet else ""))
        if f.advice:
            lines.append(f"      do: {f.advice}")
    return "\n".join(printable(line) for line in lines).lstrip("\n")


def exact(text: str) -> str:
    """Text for a cell, in which every character can be seen and is stored as it is. A
    file name with a line break or a bell in it stays different from one without."""
    return UNSEEN.sub(lambda m: f"\\u{ord(m[0]):04x}", text)


def printable(text: str) -> str:
    """A file name can hold codes that clear the screen or hide text. Show them instead."""
    text = text.replace("\n", " ").replace("\t", " ")
    return CONTROL.sub(lambda m: f"\\u{ord(m[0]):04x}", text)


def to_csv(audit: Audit, path: Path) -> None:
    """Three kinds of row, told apart by the first column: "run" says what was checked with
    which result, also when there is nothing to report; "fix", "review" and "info" are
    findings; "coverage" says how far each file was checked."""
    run = [audit.report_id, audit.created, "yes" if audit.complete else "no",
           audit.baseline.baseline_id if audit.baseline else "", audit.rules,
           _version(audit)]  # fmt: skip
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS + RUN_COLUMNS)
    rows = [["run", "(all files)", "", what, found] for what, found in about(audit)[1:]]
    rows += [row(f) for f in audit.findings]
    for c in audit.coverage:
        by_result: dict[str, list[str]] = {}
        for check, result in c.checks.items():
            by_result.setdefault(result, []).append(check)
        said = "; ".join(f"{result}: {', '.join(which)}" for result, which in by_result.items())
        line = ["coverage", c.name, c.folder, "coverage", c.status, said]
        rows.append([*line, *[""] * 4, c.url, "", c.file_id])
    width = len(COLUMNS)
    writer.writerows([_plain(v) for v in r + [""] * (width - len(r)) + run] for r in rows)
    write_private(path, "\ufeff" + out.getvalue())  # the mark tells Excel that it is UTF-8


def to_json(audit: Audit, path: Path) -> None:
    write_private(path, audit.to_json())


def _version(audit: Audit) -> str:
    data = audit._data()
    return f"{data['drivenorm_version']}/{data['extraction_version']}"


def _plain(value: str) -> str:
    """A spreadsheet program runs a cell that starts like a formula, so mark it as text."""
    risky = value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
    return "'" + value if risky or value.startswith(("\t", "\r", "\n")) else value


def tables(audit: Audit) -> dict[str, list[list[str]]]:
    """The tabs of a Google Sheet report."""
    files = [
        [f.status, f.name, f.path.removesuffix(f.name).rstrip("/"), f.format, f.detail,
         f.modified, f.scanned_at, f.url, f.file_id]
        for f in audit.files
    ]  # fmt: skip
    coverage = [
        [c.status, c.name, c.folder, *(c.checks[check] for check in CHECKS), c.url, c.file_id]
        for c in audit.coverage
    ]
    found = {
        "Findings": [COLUMNS, *(row(f) for f in audit.findings)],
        "Files": [FILE_COLUMNS, *files],
        "Coverage": [COVERAGE_COLUMNS, *coverage],
        "About": about(audit),
    }
    return {tab: [[exact(v) for v in r] for r in rows] for tab, rows in found.items()}


def without_times(tab: str, rows: list[list[str]]) -> list[list[str]]:
    """The rows with the times of the run left out. The same check of the same files gives
    the same report, however often it is run, and the report keeps the times of the first.
    Only a real time is left out: anything else in its place is somebody's edit."""

    def hide(r: list[str], n: int) -> list[str]:
        return [*r[:n], "(time)", *r[n + 1 :]] if len(r) > n and TIME.fullmatch(r[n]) else r

    if tab == "Files":
        return [hide(r, FILE_COLUMNS.index("Read")) for r in rows]
    if tab == "About":
        return [hide(r, 1) if r[:1] == ["Created"] else r for r in rows]
    return rows


def about(audit: Audit) -> list[list[str]]:
    b = audit.baseline
    lines = [
        ["What", "Value"],
        ["Report", audit.report_id],
        ["Created", audit.created],
        ["Scope", audit.scope],
        ["Result", audit.result],
        ["Run finished", "yes"],
        ["Every file checked", "yes" if audit.complete else "no: some files could not be read"],
        ["Every file read in full", "yes" if audit.read_in_full else "no"],
        *([f"Files {s}", f"{n:,}: {STATUSES[s]}"] for s, n in audit.statuses.items()),
        *(
            [f"Not supported: {kind}", f"{n:,} file{'' if n == 1 else 's'}: not checked"]
            for kind, n in audit.unsupported.items()
        ),
        ["Baseline", f"{b.baseline_id}, {b.files:,} files, recorded {b.recorded}" if b else "none"],
    ]
    if b and b.not_read:
        lines.append(["Baseline misses", f"{b.not_read:,} files that could not be read"])
    if b:
        lines.append(["Rows read per tab for the baseline", f"at most {b.max_rows:,}"])
    lines += [
        ["Rules", f"{audit.rules}, {audit.rule_count:,} in all"],
        *(["Rule that fits no file", idle] for idle in audit.idle),
        *(["Rule that fits more folders", said] for said in audit.ambiguous),
        *([f"Setting {k}", f"{v}"] for k, v in audit.settings.items()),
        ["Rows read per tab", f"at most {audit.max_rows:,}"],
        *([f"Not judged in {KIND_NAMES[k]}", ", ".join(v)] for k, v in audit.unjudged.items()),
        *(
            ["Too common to report", f"{KIND_NAMES[k]}: {v}"]
            for k, vs in audit.common.items()
            for v in vs
        ),
        ["drivenorm / extraction version", _version(audit)],
        *(["Please note", limit] for limit in LIMITS),
    ]
    return lines


def describe_baseline(baseline: Baseline, info: BaselineInfo | None = None) -> str:
    """The recorded baseline as text, so a person can see what will count as normal."""
    lines = [f"Baseline of {len(baseline):,} files"]
    if info:
        lines[0] += f", recorded {info.recorded[:10]} (ID {info.baseline_id})"
        if info.not_read:
            lines.append(f"  It is incomplete: {info.not_read:,} files could not be read")
        if info.files > len(baseline):
            lines.append(f"  {info.files - len(baseline):,} more are exempt by your rules")
    lines += [f"  {n:,} × {fmt}" for fmt, n in baseline.formats.most_common() if n]

    lines += ["", "Folders"]
    folders = [baseline.names.get(f, f) for f, n in baseline.folders.items() if n]
    deepest = max((f.count("/") + 1 for f in folders if f), default=0)
    lines.append(f"  {len([f for f in folders if f]):,} folders with files, up to {deepest} deep")
    loose = baseline.loose
    lines.append(f"  {loose:,} file{'' if loose == 1 else 's'} at the top of the Drive")
    for folder, _ in baseline.folders.most_common():
        norm = baseline.folder_norm(folder)
        if norm:
            said = f"{norm.files:,} of {norm.total:,} files named '{norm.value}'"
            lines.append(f"  {baseline.folder_name(folder) or '(top)'}: {said}")
    for category in sorted(baseline.category_folders):
        home = baseline.home_of(category)
        if home:
            where = baseline.folder_name(home.value) or "(top)"
            said = f"{home.files:,} of {home.total:,} in {where}"
            lines.append(f"  '{category}: …' files: {said}")

    for kind, name in KIND_NAMES.items():
        found = set(baseline.tracks(kind))
        if not found:
            continue
        lines += ["", name]
        order = [t for f in FEATURES for t in sorted(found) if t.partition(",")[0] == f]
        for track in order:
            if track not in FOLDER:
                lines.append(f"  {track}: {_habit(baseline, kind, track)}")
    return "\n".join(printable(line) for line in lines)


def _habit(baseline: Baseline, kind: str, track: str) -> str:
    total, norm = baseline.total(kind, track), baseline.norm(kind, track)
    if total < baseline.rules.settings.min_files:
        return f"not enough to judge ({total:,} file{'' if total == 1 else 's'})"
    if track in PRESENCE:
        having = baseline.files_with[kind, track]
        said = f"{having:,} of {total:,} files have this ({percent(having / total)})"
        return said if norm else f"{said}, so nothing is reported"
    if norm:
        return f"{norm.value} ({norm.files:,} of {total:,} files, {percent(norm.files / total)})"
    return f"no single habit in {total:,} files, so nothing is reported"
