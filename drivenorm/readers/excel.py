"""Excel files (.xlsx), read without converting them."""

from __future__ import annotations

from typing import IO, Any

import openpyxl
from openpyxl.worksheet.worksheet import Worksheet

from drivenorm.facts import FileFacts
from drivenorm.readers.cells import CellScan

POINTS_TO_PIXELS = 4 / 3
DEFAULT_ROW_POINTS = 15.0


def read(source: IO[bytes], facts: FileFacts, max_rows: int) -> FileFacts:
    book = openpyxl.load_workbook(source, data_only=True)
    for tab in book.worksheets:
        _tab(facts, tab, max_rows)
    return facts


def _tab(facts: FileFacts, tab: Worksheet, max_rows: int) -> None:
    scan = CellScan(facts, tab.title)
    if tab.max_row > max_rows:
        facts.notes.append(
            f"Tab '{tab.title}': only the first {max_rows:,} of {tab.max_row:,} rows were read"
        )
    default_height = tab.sheet_format.defaultRowHeight or DEFAULT_ROW_POINTS
    for row in tab.iter_rows(max_row=min(tab.max_row, max_rows)):
        height = tab.row_dimensions[row[0].row].height or default_height
        facts.add("row height", f"{round(height * POINTS_TO_PIXELS)} px", where=tab.title)
        for cell in row:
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
            )
    # Excel has no fixed grid, so there are no unused rows to report.
    scan.finish()
    for ranges in tab.conditional_formatting:
        for rule in ranges.rules:
            fill = rule.dxf.fill if rule.dxf else None
            color = _color(fill.bgColor) if fill else None
            if color:
                facts.add("conditional formatting color", color, where=tab.title)


def _color(color: Any) -> str | None:
    """Theme and indexed colors depend on the reader's settings, so they are skipped."""
    if color is None or color.type != "rgb" or not isinstance(color.rgb, str):
        return None
    return f"#{color.rgb[-6:].lower()}"
