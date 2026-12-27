"""Excel files (.xlsx), read without converting them."""

from __future__ import annotations

import zipfile
from typing import IO, Any

import openpyxl
from lxml import etree
from openpyxl.cell.cell import MergedCell
from openpyxl.worksheet.worksheet import Worksheet

from drivenorm.facts import FileFacts
from drivenorm.readers.cells import CellScan

POINTS_TO_PIXELS = 4 / 3
DEFAULT_ROW_POINTS = 15.0
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def read(source: IO[bytes], facts: FileFacts, max_rows: int) -> FileFacts:
    book = openpyxl.load_workbook(source, data_only=True)
    for tab in book.worksheets:
        _tab(facts, tab, max_rows)
    with zipfile.ZipFile(source) as archive:
        if any(name.startswith("xl/charts/") for name in archive.namelist()):
            facts.notes.append("The text of charts was not read")
    if empty := _without_result(source):
        facts.notes.append(
            f"Formulas without a saved result: {empty:,}. If they show an error, it was not seen"
        )
    return facts


def _without_result(source: IO[bytes]) -> int:
    """Formulas that no program has calculated yet. openpyxl shows them as empty cells."""
    count = 0
    with zipfile.ZipFile(source) as archive:
        for name in archive.namelist():
            if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                with archive.open(name) as part:
                    for _, cell in etree.iterparse(part, tag=f"{MAIN}c", resolve_entities=False):
                        if cell.find(f"{MAIN}f") is not None:
                            # An empty result is a result when it is a text.
                            seen = cell.findtext(f"{MAIN}v") or cell.get("t") == "str"
                            count += not seen
                        cell.clear()
    return count


def _tab(facts: FileFacts, tab: Worksheet, max_rows: int) -> None:
    scan = CellScan(facts, tab.title)
    # Only cells that are in the file. One stray cell at the bottom right corner would
    # otherwise make a grid of 17 billion.
    cells = sorted((c for c in tab._cells.values() if c.row <= max_rows), key=_position)
    if tab.max_row > max_rows:
        facts.notes.append(
            f"Tab '{tab.title}': only the first {max_rows:,} of {tab.max_row:,} rows were read"
        )
    default_height = tab.sheet_format.defaultRowHeight or DEFAULT_ROW_POINTS
    for row in sorted({c.row for c in cells}):
        height = tab.row_dimensions[row].height or default_height
        facts.add("row height", f"{round(height * POINTS_TO_PIXELS)} px", where=tab.title)
    for cell in cells:
        if isinstance(cell, MergedCell):
            continue  # part of another cell
        value = cell.value
        scan.cell(
            cell.row - 1,
            cell.column - 1,
            "" if value is None else str(value),
            font=cell.font.name or "Calibri",
            size=cell.font.sz,
            color=_color(cell.font.color),
            fill=_color(cell.fill.fgColor) if cell.fill.fill_type == "solid" else None,
            note=cell.comment.text if cell.comment else "",
            error=cell.data_type == "e",
            number=not isinstance(value, str),
            link=cell.hyperlink is not None,
        )
    # Excel has no fixed grid, so there are no unused rows to report.
    scan.finish()
    for ranges in tab.conditional_formatting:
        for rule in ranges.rules:
            fill = rule.dxf.fill if rule.dxf else None
            color = _color(fill.bgColor) if fill else None
            if color:
                facts.add("conditional formatting color", color, where=tab.title)


def _position(cell: Any) -> tuple[int, int]:
    return cell.row, cell.column


def _color(color: Any) -> str | None:
    """Theme and indexed colors depend on the reader's settings, so they are skipped."""
    if color is None or color.type != "rgb" or not isinstance(color.rgb, str):
        return None
    return f"#{color.rgb[-6:].lower()}"
