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
from drivenorm.compare import KIND_NAMES, NOTE, Finding, percent
from drivenorm.features import FEATURES, FOLDER, PRESENCE
from drivenorm.files import write_private
from drivenorm.store import PARTIAL, STALE, UNREADABLE, BaselineInfo

COLUMNS = ["Level", "File", "Folder", "What", "Found", "Evidence", "Suggestion", "Judged by",
           "First place", "Example", "Link", "Finding ID", "File ID", "Modified"]  # fmt: skip
RUN_COLUMNS = ["Report", "Created", "Complete", "Baseline", "Rules", "Version"]
FILE_COLUMNS = ["Status", "File", "Folder", "Type", "Detail", "Modified", "Read", "Link", "File ID"]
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
        lines.append(f"{audit.unsupported:,} of other types, such as PDFs, are not checked")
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


def printable(text: str) -> str:
    """A file name can hold codes that clear the screen or hide text. Show them instead."""
    text = text.replace("\n", " ").replace("\t", " ")
    return CONTROL.sub(lambda m: f"\\u{ord(m[0]):04x}", text)


def to_csv(audit: Audit, path: Path) -> None:
    """The findings, each with the run it came from. A file that was not checked has a row
    too, so the gaps cannot get lost on the way to another program."""
    run = [audit.report_id, audit.created, "yes" if audit.complete else "no",
           audit.baseline.baseline_id if audit.baseline else "", audit.rules,
           _version(audit)]  # fmt: skip
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS + RUN_COLUMNS)
    notes = [
        Finding("(all files)", "", "info", what, ", ".join(found), "", "", NOTE)
        for what, by_kind in (
            ("not judged", audit.unjudged),
            ("too common to report", audit.common),
        )
        for found in by_kind.values()
        if len(audit.files) > 1
    ]
    writer.writerows([_plain(v) for v in row(f) + run] for f in [*audit.findings, *notes])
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
    return {
        "Findings": [COLUMNS, *(row(f) for f in audit.findings)],
        "Files": [FILE_COLUMNS, *files],
        "About": about(audit),
    }


def about(audit: Audit) -> list[list[str]]:
    b = audit.baseline
    lines = [
        ["What", "Value"],
        ["Report", audit.report_id],
        ["Created", audit.created],
        ["Scope", audit.scope],
        ["Complete", "yes" if audit.complete else "no: some files could not be checked"],
        *([f"Files {s}", f"{n:,}: {STATUSES[s]}"] for s, n in audit.statuses.items()),
        ["Files of other types", f"{audit.unsupported:,}: not checked"],
        ["Baseline", f"{b.baseline_id}, {b.files:,} files, recorded {b.recorded}" if b else "none"],
    ]
    if b and b.not_read:
        lines.append(["Baseline misses", f"{b.not_read:,} files that could not be read"])
    if b:
        lines.append(["Rows read per tab for the baseline", f"at most {b.max_rows:,}"])
    lines += [
        ["Rules", f"{audit.rules}, {audit.rule_count:,} in all"],
        *(["Rule that fits no file", idle] for idle in audit.idle),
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
    folders = [f for f, n in baseline.folders.items() if n]
    deepest = max((f.count("/") + 1 for f in folders if f), default=0)
    lines.append(f"  {len([f for f in folders if f]):,} folders with files, up to {deepest} deep")
    loose = baseline.folders[""]
    lines.append(f"  {loose:,} file{'' if loose == 1 else 's'} at the top of the Drive")
    for folder, _ in baseline.folders.most_common():
        norm = baseline.folder_norm(folder)
        if norm:
            said = f"{norm.files:,} of {norm.total:,} files named '{norm.value}'"
            lines.append(f"  {folder or '(top)'}: {said}")
    for category in sorted(baseline.category_folders):
        home = baseline.home_of(category)
        if home:
            said = f"{home.files:,} of {home.total:,} in {home.value or '(top)'}"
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
