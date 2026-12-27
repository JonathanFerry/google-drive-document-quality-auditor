"""Google Sheets: facts from the JSON that spreadsheets.get returns."""

from __future__ import annotations

from collections import Counter
from typing import Any

from drivenorm.colors import from_google, unresolved
from drivenorm.facts import FileFacts
from drivenorm.readers.cells import CellScan, narrow_columns

Json = dict[str, Any]

TAB_FIELDS = (
    "properties(defaultFormat.textFormat.fontFamily,spreadsheetTheme.themeColors),"
    "sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)),"
    "conditionalFormats,merges)"
)
CELL_FIELDS = (
    "sheets(properties.title,data(startRow,rowMetadata.pixelSize,columnMetadata.pixelSize,"
    "rowData.values(formattedValue,note,hyperlink,userEnteredValue.formulaValue,"
    "effectiveValue(errorValue.type,numberValue,boolValue),dataValidation.condition.type,"
    "effectiveFormat(backgroundColorStyle,wrapStrategy,textRotation,"
    "textFormat(fontFamily,fontSize,bold,foregroundColorStyle)))))"
)


def read(book: Json, tabs: dict[str, Json], facts: FileFacts, max_rows: int) -> FileFacts:
    """``book`` is the answer to TAB_FIELDS; ``tabs`` maps a tab's title to its grid data."""
    default = (
        book.get("properties", {}).get("defaultFormat", {}).get("textFormat", {}).get("fontFamily")
        or "Arial"
    )
    pairs = book.get("properties", {}).get("spreadsheetTheme", {}).get("themeColors", [])
    scheme = {p.get("colorType", ""): c for p in pairs if (c := from_google(p.get("color")))}
    for sheet in book.get("sheets", []):
        props = sheet.get("properties", {})
        title = props.get("title", "")
        facts.here = f"#gid={props['sheetId']}" if "sheetId" in props else ""
        for rule in sheet.get("conditionalFormats", []):
            _conditional(facts, rule, title)
        if title in tabs:
            _tab(facts, sheet, tabs[title], default, scheme, max_rows)
    return facts


def _conditional(facts: FileFacts, rule: Json, title: str) -> None:
    fmt, scale = rule.get("booleanRule", {}).get("format", {}), rule.get("gradientRule", {})
    condition = rule.get("booleanRule", {}).get("condition", {}).get("type", "")
    colors = [
        (fmt.get("backgroundColorStyle"), "fill"),
        (fmt.get("textFormat", {}).get("foregroundColorStyle"), "text"),
        *((scale.get(p, {}).get("colorStyle"), "scale")
          for p in ("minpoint", "midpoint", "maxpoint")),
    ]  # fmt: skip
    for style, what in colors:
        color = from_google(style)
        if color:
            facts.add("conditional formatting color", color, where=title,
                      snippet=f"{what} color of a rule {condition}".strip())  # fmt: skip


def merged_cells(merges: list[Json]) -> set[tuple[int, int]]:
    return {
        (r, c)
        for m in merges
        for r in range(m.get("startRowIndex", 0), min(m.get("endRowIndex", 0), 1000))
        for c in range(m.get("startColumnIndex", 0), m.get("endColumnIndex", 0))
    }


def column_widths(data: Json) -> dict[int, int]:
    found = enumerate(data.get("columnMetadata", []))
    return {c: meta["pixelSize"] for c, meta in found if "pixelSize" in meta}


def _tab(
    facts: FileFacts, sheet: Json, data: Json, default_font: str, scheme: dict[str, str],
    max_rows: int,
) -> None:  # fmt: skip
    title, grid = (
        sheet["properties"].get("title", ""),
        sheet["properties"].get("gridProperties", {}),
    )
    scan = CellScan(facts, title)
    for r, row in enumerate(data.get("rowData", [])):
        for c, cell in enumerate(row.get("values", [])):
            _cell(scan, r, c, cell, default_font, scheme)
    table = [dict(enumerate(row.get("values", []))) for row in data.get("rowData", [])]
    merged = merged_cells(sheet.get("merges", []))
    for r, c, text, width, needs in narrow_columns(table, column_widths(data), merged):
        facts.add("narrow column", "narrower than its heading", where=scan.at(r, c),
                  snippet=f"{text} ({width} px, needs about {needs} px)")  # fmt: skip
    rows, columns = grid.get("rowCount", 0), grid.get("columnCount", 0)
    read = data.get("rowsRead", min(rows, max_rows))
    if rows > read:
        facts.notes.append(f"Tab '{title}': only the first {read:,} of {rows:,} rows were read")
        scan.finish()
    else:
        scan.finish(rows, columns)
    facts.here = scan.link
    heights = Counter(m["pixelSize"] for m in data.get("rowMetadata", []) if "pixelSize" in m)
    for pixels, n in heights.items():
        facts.add("row height", f"{pixels} px", n, where=title)


def _cell(
    scan: CellScan, row: int, column: int, cell: Json, default_font: str, scheme: dict[str, str]
) -> None:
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
        link="hyperlink" in cell,
        used=bool(condition) or "formulaValue" in cell.get("userEnteredValue", {}),
    )
    shows = cell.get("formattedValue", "")
    for style, what in (
        ("" if "hyperlink" in cell or not shows else text.get("foregroundColorStyle"), "text"),
        (fmt.get("backgroundColorStyle"), "fill"),
    ):
        if why := unresolved(style, scheme, what):
            scan.facts.add("unresolved color", why, where=scan.where(row, column), snippet=shows)
