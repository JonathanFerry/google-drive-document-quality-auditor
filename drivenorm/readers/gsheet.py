"""Google Sheets: facts from the JSON that spreadsheets.get returns."""

from __future__ import annotations

from collections import Counter
from typing import Any

from drivenorm.colors import from_google
from drivenorm.facts import FileFacts
from drivenorm.readers.cells import CellScan

Json = dict[str, Any]

TAB_FIELDS = (
    "properties.defaultFormat.textFormat.fontFamily,"
    "sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)),"
    "conditionalFormats)"
)
CELL_FIELDS = (
    "sheets(properties.title,data(startRow,rowMetadata.pixelSize,rowData.values("
    "formattedValue,note,effectiveValue(errorValue.type,numberValue),dataValidation.condition.type,"
    "effectiveFormat(backgroundColorStyle,"
    "textFormat(fontFamily,fontSize,foregroundColorStyle)))))"
)


def read(book: Json, tabs: dict[str, Json], facts: FileFacts, max_rows: int) -> FileFacts:
    """``book`` is the answer to TAB_FIELDS; ``tabs`` maps a tab's title to its grid data."""
    default = (
        book.get("properties", {}).get("defaultFormat", {}).get("textFormat", {}).get("fontFamily")
        or "Arial"
    )
    for sheet in book.get("sheets", []):
        props = sheet.get("properties", {})
        title = props.get("title", "")
        for rule in sheet.get("conditionalFormats", []):
            _conditional(facts, rule, title)
        if title in tabs:
            _tab(facts, title, props.get("gridProperties", {}), tabs[title], default, max_rows)
    return facts


def _conditional(facts: FileFacts, rule: Json, title: str) -> None:
    fmt = rule.get("booleanRule", {}).get("format", {})
    color = from_google(fmt.get("backgroundColorStyle"))
    if color:
        facts.add("conditional formatting color", color, where=title)


def _tab(
    facts: FileFacts, title: str, grid: Json, data: Json, default_font: str, max_rows: int
) -> None:
    scan = CellScan(facts, title)
    for r, row in enumerate(data.get("rowData", [])):
        for c, cell in enumerate(row.get("values", [])):
            _cell(scan, r, c, cell, default_font)
    rows, columns = grid.get("rowCount", 0), grid.get("columnCount", 0)
    read = data.get("rowsRead", min(rows, max_rows))
    if rows > read:
        facts.notes.append(f"Tab '{title}': only the first {read:,} of {rows:,} rows were read")
        scan.finish()
    else:
        scan.finish(rows, columns)
    heights = Counter(m["pixelSize"] for m in data.get("rowMetadata", []) if "pixelSize" in m)
    for pixels, n in heights.items():
        facts.add("row height", f"{pixels} px", n, where=title)


def _cell(scan: CellScan, row: int, column: int, cell: Json, default_font: str) -> None:
    fmt = cell.get("effectiveFormat", {})
    text = fmt.get("textFormat", {})
    condition = cell.get("dataValidation", {}).get("condition", {}).get("type")
    scan.cell(
        row,
        column,
        cell.get("formattedValue", ""),
        font=text.get("fontFamily", default_font),
        size=text.get("fontSize"),
        color=from_google(text.get("foregroundColorStyle")),
        fill=from_google(fmt.get("backgroundColorStyle")),
        note=cell.get("note", ""),
        error="errorValue" in cell.get("effectiveValue", {}),
        number="numberValue" in cell.get("effectiveValue", {}),
        checkbox=condition == "BOOLEAN",
    )
