"""Reports: findings, and the baseline in plain words."""

from __future__ import annotations

import csv
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from drivenorm.baseline import Baseline
from drivenorm.compare import KIND_NAMES, Finding, percent
from drivenorm.drive import execute
from drivenorm.features import FEATURES, FOLDER, PRESENCE

COLUMNS = ["Level", "File", "Folder", "What", "Found", "Evidence", "Suggestion", "Judged by",
           "First place", "Example", "Link"]  # fmt: skip
BATCH = 2000


def row(f: Finding) -> list[str]:
    return [f.level, f.name, f.folder, f.feature, f.found, f.evidence, f.advice, f.basis, f.where,
            f.snippet, f.url]  # fmt: skip


def summary(findings: Sequence[Finding], checked: int) -> str:
    levels = Counter(f.level for f in findings)
    flagged = len({(f.folder, f.name, f.url) for f in findings if f.level != "info"})
    return (
        f"{checked:,} file{'' if checked == 1 else 's'} checked, {flagged:,} with differences: "
        f"{levels['fix']:,} to fix, {levels['review']:,} to review"
    )


def to_text(findings: Sequence[Finding]) -> str:
    lines: list[str] = []
    current = None
    for f in findings:
        if (f.folder, f.name, f.url) != current:
            current = (f.folder, f.name, f.url)
            lines += ["", f"{f.folder}/{f.name}" if f.folder else f.name]
        lines.append(f"  [{f.level}] {f.feature}: {f.found}")
        if f.evidence:
            lines.append(f"      why: {f.evidence}")
        if f.where and f.where != "file name":
            lines.append(f"      where: {f.where}" + (f"  “{f.snippet}”" if f.snippet else ""))
        if f.advice:
            lines.append(f"      do: {f.advice}")
    return "\n".join(lines).lstrip("\n")


def to_csv(findings: Sequence[Finding], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.writer(out)
        writer.writerow(COLUMNS)
        writer.writerows([[_plain(v) for v in row(f)] for f in findings])


def _plain(value: str) -> str:
    """A spreadsheet program runs a cell that starts like a formula, so mark it as text."""
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def to_google_sheet(sheets: Any, findings: Sequence[Finding], title: str, font: str) -> str:
    """Make a new Google Sheet and return its link. No other file is touched."""
    api = sheets.spreadsheets()
    rows = [COLUMNS, *(row(f) for f in findings)]
    grid = {"rowCount": len(rows), "columnCount": len(COLUMNS), "frozenRowCount": 1}
    body = {
        "properties": {
            "title": title,
            "defaultFormat": {"textFormat": {"fontFamily": font}},
        },
        "sheets": [{"properties": {"title": "Findings", "gridProperties": grid}}],
    }
    if len(rows) == 1:
        grid["rowCount"] = 2  # Google does not allow a tab that is all frozen
    fields = "spreadsheetId,spreadsheetUrl,sheets.properties.sheetId"
    book = execute(api.create(body=body, fields=fields))
    for start in range(0, len(rows), BATCH):
        execute(
            api.values().update(
                spreadsheetId=book["spreadsheetId"],
                range=f"Findings!A{start + 1}",
                valueInputOption="RAW",  # text from a file is never run as a formula
                body={"values": rows[start : start + BATCH]},
            )
        )
    tab = book["sheets"][0]["properties"]["sheetId"]
    bold = {
        "repeatCell": {
            "range": {"sheetId": tab, "startRowIndex": 0, "endRowIndex": 1},
            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
            "fields": "userEnteredFormat.textFormat.bold",
        }
    }
    filters = {"setBasicFilter": {"filter": {"range": {"sheetId": tab}}}}
    execute(
        api.batchUpdate(spreadsheetId=book["spreadsheetId"], body={"requests": [bold, filters]})
    )
    return str(book["spreadsheetUrl"])


def describe_baseline(baseline: Baseline, recorded: str | None = None) -> str:
    """The recorded baseline as text, so a person can see what will count as normal."""
    lines = [
        f"Baseline of {len(baseline):,} files" + (f", recorded {recorded}" if recorded else "")
    ]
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
            style, n, total = norm
            lines.append(f"  {folder or '(top)'}: {n:,} of {total:,} files named '{style}'")
    for category in sorted(baseline.category_folders):
        home = baseline.home_of(category)
        if home:
            folder, n, total = home
            lines.append(f"  '{category}: …' files: {n:,} of {total:,} in {folder or '(top)'}")

    for kind, name in KIND_NAMES.items():
        if not baseline.kinds[kind]:
            continue
        lines += ["", f"{name} ({baseline.kinds[kind]:,})"]
        for feature in FEATURES:
            total = baseline.total(kind, feature)
            seen = baseline.files_with[kind, feature]
            if feature in FOLDER or not total or (feature in PRESENCE and not seen):
                continue
            norm = baseline.norm(kind, feature)
            if norm and feature in PRESENCE:
                said = f"{percent(1 - norm[1])} of files have this"
            elif norm:
                said = f"{norm[0]} ({percent(norm[1])} of {total:,} files)"
            elif total < baseline.rules.settings.min_files:
                said = f"not enough to judge ({total:,} file{'' if total == 1 else 's'})"
            else:
                said = "no single habit, so nothing is reported"
            lines.append(f"  {feature}: {said}")
    return "\n".join(lines)
