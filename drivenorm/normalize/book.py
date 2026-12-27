"""One Google spreadsheet, for changing it. See models.py for what a model does.

Google offers no way to say "only if nobody changed it since" for a spreadsheet. So each
request names single cells, and the whole file is compared before and after.
"""

from __future__ import annotations

import copy
import itertools
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from functools import cached_property
from typing import Any

from drivenorm.colors import from_google
from drivenorm.normalize.models import (
    LISTED,
    UNSURE,
    Edit,
    Json,
    Spot,
    clipped,
    digest,
    enough,
    number,
    rgb,
    shown,
    starts,
    units,
)
from drivenorm.normalize.words import TEXT_CHECKS, Change, changed, instances, nth
from drivenorm.readers.cells import (
    IMPORT_NOTE,
    NO,
    YES,
    answers,
    column_letter,
    narrow_columns,
    said,
    typed_error,
)
from drivenorm.readers.gsheet import column_widths, merged_cells
from drivenorm.text import PATTERNS

# What a tab has besides its cells, and what a person calls it. Each can need cells that look
# unused, and each has to be the same after a change.
STRUCTURES = {
    "conditionalFormats": "conditional formatting",
    "basicFilter": "a filter",
    "filterViews": "a filter view",
    "protectedRanges": "a protected area",
    "tables": "a table",
    "bandedRanges": "a color pattern",
    "charts": "a chart",
    "slicers": "a slicer",
    "rowGroups": "a group",
    "columnGroups": "a group",
    "developerMetadata": "a mark of another program",
}
TAB_FIELDS = (
    "properties.defaultFormat.textFormat.fontFamily,"
    "sheets(properties(sheetId,title,sheetType,index,hidden,gridProperties(rowCount,columnCount,"
    "frozenRowCount,frozenColumnCount)),merges,conditionalFormats,basicFilter,filterViews,"
    "protectedRanges(protectedRangeId,range,namedRangeId,description,warningOnly,"
    "unprotectedRanges),tables,bandedRanges,charts,slicers,rowGroups,columnGroups,"
    "developerMetadata),namedRanges(namedRangeId,name,range),dataSources.dataSourceId"
)
_LOOK = (
    "backgroundColorStyle,textRotation,textFormat(fontFamily,fontSize,bold,foregroundColorStyle)"
)
CELL_FIELDS = (
    "sheets(properties.title,data(startRow,rowMetadata(pixelSize,developerMetadata),"
    "columnMetadata(pixelSize,developerMetadata),"
    "rowData.values("
    "userEnteredValue,effectiveValue,formattedValue,note,hyperlink,textFormatRuns,chipRuns,"
    f"dataValidation,pivotTable,userEnteredFormat,effectiveFormat(wrapStrategy,{_LOOK}))))"
)
# These give another result each time, so a new result says nothing about an edit.
CHANGING = re.compile(r"\b(NOW|TODAY|RAND|RANDBETWEEN|RANDARRAY|GOOGLEFINANCE|IMPORT\w+)\(", re.I)
FIELD = {
    "font": "textFormat.fontFamily",
    "font of empty cells": "textFormat.fontFamily",
    "text size": "textFormat.fontSize",
    "text color": "textFormat.foregroundColorStyle",
    "link color": "textFormat.foregroundColorStyle",
    "cell color": "backgroundColorStyle",
}
Cell = tuple[str, int, int]  # tab ID, row, column
# The sentence that Google's import writes, in one line of a note. It has to be a sentence of
# its own: "This list was imported from Microsoft Excel" is what a person says.
METADATA = re.compile(
    r"(?:^|(?<=[.!?]))\s*imported from microsoft excel(?:\s*:)?(?:\s*version \d+(?:\.\d+)*)?"
    r"(?:\s*on \d{1,4}[/.-]\d{1,2}(?:[/.-]\d{2,4})?"
    r"(?:,?\s+(?:at )?\d{1,2}:\d\d(?::\d\d)?(?: ?[ap]m)?)?)?\s*(?:\.(?=\s|$)|$)\s*",
    re.I,
)
_REFERENCE = re.compile(
    r"(?:('(?:[^']|'')+'|[\w.]+)!)?(?<![\w$])\$?([A-Z]{1,3})?\$?(\d+)?"
    r"(?::\$?([A-Z]{1,3})?\$?(\d+)?)?(?![\w(])",
    re.I,
)
_QUOTED = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*\"""")
_BY_POSITION = re.compile(r"\b(INDIRECT|OFFSET|ROWS|COLUMNS|ADDRESS|CELL)\(", re.I)
_CALLS = re.compile(r"([A-Z][\w.]*)\(", re.I)
# A text in quotes, or one cell. A formula of nothing but these, joined, shows texts as they are.
_PIECE = re.compile(
    r"""\s*(?:"((?:[^"]|"")*)"|(?:('(?:[^']|'')+'|[\w.]+)!)?\$?([A-Z]{1,3})\$?(\d+)(?![\w(:]))\s*""",
    re.I,
)
_JOINED = re.compile(r"=\s*CONCATENATE\((.*)\)\s*", re.I | re.S)
SMALL = 100  # cells
_DEEPEST = 50  # formulas that show each other's text
_AREA = {"sheetId", "startRowIndex", "endRowIndex", "startColumnIndex", "endColumnIndex"}
_NAMED_AREA = {"range", "ranges", "dataRange", "source", "sources", "unprotectedRanges",
               "dimensionRange"}  # fmt: skip
# These give the same for A2:A however many empty cells it ends with.
_IGNORE_EMPTY = frozenset(
    "SUM COUNT COUNTA MAX MIN AVERAGE VLOOKUP IF IFERROR ROUND AND OR NOT ABS".split()  # noqa: SIM905
)
# Everything else may fill more cells than its own, and need the empty ones for that.
_ONE_CELL = _IGNORE_EMPTY | frozenset(
    "SUMIF SUMIFS COUNTIF COUNTIFS COUNTBLANK COUNTUNIQUE AVERAGEIF AVERAGEIFS SUMPRODUCT MEDIAN "  # noqa: SIM905
    "STDEV VAR MOD INT ROUNDUP ROUNDDOWN CEILING FLOOR SQRT POWER LOG LOG10 LN EXP PI PRODUCT "
    "SUBTOTAL RANK LARGE SMALL PERCENTILE IFNA IFS SWITCH ISBLANK ISERROR ISNUMBER ISTEXT ISNA "
    "TODAY NOW DATE DATEVALUE DATEDIF DAY MONTH YEAR WEEKDAY WEEKNUM EDATE EOMONTH NETWORKDAYS "
    "WORKDAY TIME HOUR MINUTE CONCATENATE CONCAT JOIN TEXTJOIN TEXT LEFT RIGHT MID LEN TRIM UPPER "
    "LOWER PROPER SUBSTITUTE REPLACE FIND SEARCH REGEXMATCH REGEXREPLACE VALUE HYPERLINK IMAGE "
    "MATCH HLOOKUP ROW COLUMN COUNTBLANK CHAR CODE RAND RANDBETWEEN SPARKLINE INDEX".split()
)
# These hand on what they are given, so they fill many cells if that is an area.
_HANDS_ON = frozenset({"IF", "IFERROR", "IFNA", "IFS", "SWITCH", "INDEX"})
_INNERMOST = re.compile(r"([A-Z][\w.]*)?\(([^()]*)\)", re.I)


class Book:
    revision = ""

    def __init__(self, book: Json, tabs: dict[str, Json]) -> None:
        self.blocked = ""
        self.default = (
            book.get("properties", {}).get("defaultFormat", {}).get("textFormat", {})
            .get("fontFamily") or "Arial"
        )  # fmt: skip
        self.names: dict[str, str] = {}
        self.cells: dict[Cell, Json] = {}
        self.heights: dict[tuple[str, int], int] = {}
        self.widths: dict[str, dict[int, int]] = {}
        self.sheets: dict[str, Json] = {}
        self.unread: set[str] = set()  # tabs of which only a part was read
        self.marked: dict[tuple[str, str], int] = {}  # the last row or column with a mark
        self.areas = {str(n.get("name", "")).casefold() for n in book.get("namedRanges", [])}
        self.areas |= {str(t.get("name", "")).casefold() for s in book.get("sheets", [])
                       for t in s.get("tables", [])}  # names that stand for cells  # fmt: skip
        self.named = book.get("namedRanges", [])
        self.connected = bool(book.get("dataSources"))
        self.rest: list[Any] = []
        self.structures: list[Any] = [_structure(self.named)]
        for sheet in book.get("sheets", []):
            props = sheet.get("properties", {})
            title, tab = props.get("title", ""), str(props.get("sheetId", 0))
            self.names[tab], self.sheets[tab] = title, sheet
            grid = props.get("gridProperties", {})
            self.rest.append([tab, title, grid.get("rowCount"), grid.get("columnCount"),
                              sheet.get("merges", []), grid.get("frozenRowCount", 0),
                              grid.get("frozenColumnCount", 0)])  # fmt: skip
            self.structures.append([tab, props.get("index"), props.get("hidden", False),
                                    {k: _structure(sheet[k]) for k in STRUCTURES if sheet.get(k)}]
                                   )  # fmt: skip
            data = tabs.get(title, {})
            for side, metas in (("ROWS", "rowMetadata"), ("COLUMNS", "columnMetadata")):
                marks = {n: m["developerMetadata"] for n, m in enumerate(data.get(metas, []))
                         if m.get("developerMetadata")}  # fmt: skip
                self.marked[tab, side] = max(marks, default=-1)
                self.structures += [[tab, side, n, _structure(m)] for n, m in marks.items()]
            self.widths[tab] = column_widths(data)
            if data.get("rowsRead", 0) < grid.get("rowCount", 0):
                self.unread.add(tab)
            for r, row in enumerate(data.get("rowData", [])):
                for c, cell in enumerate(row.get("values", [])):
                    self.cells[tab, r, c] = cell
            for r, meta in enumerate(data.get("rowMetadata", [])):
                if "pixelSize" in meta:
                    self.heights[tab, r] = meta["pixelSize"]
        self._lists: list[tuple[str, int, int, int, int]] | None = []  # None: cannot be told
        for (tab, _, _), cell in self.cells.items():
            condition = cell.get("dataValidation", {}).get("condition", {})
            if condition.get("type") == "ONE_OF_RANGE" and self._lists is not None:
                area = self._range(condition["values"][0].get("userEnteredValue", ""), tab)
                self._lists = None if area is None else [*self._lists, area]

    def _range(self, said: str, tab: str) -> tuple[str, int, int, int, int] | None:
        """=Log!$A$2:$A as (tab, top, left, bottom, right)."""
        title, _, cells = said.lstrip("=").rpartition("!")
        title = title.strip("'").replace("''", "'")
        tabs = [t for t, name in self.names.items() if name == title] if title else [tab]
        m = re.fullmatch(
            r"([A-Z]{0,3})(\d*)(?::([A-Z]{0,3})(\d*))?", cells.replace("$", "").upper()
        )
        if not m or not cells or not tabs:
            return None  # such as the name of a named area
        if m[3] is None and not (m[1] and m[2]):
            return None
        left, top, right, bottom = m[1], m[2], m[3], m[4]
        if right is None:
            right, bottom = left, top
        far = 10**8
        return (tabs[0], int(top or 1) - 1, _column(left) if left else 0,
                int(bottom or far) - 1, _column(right) if right else far)  # fmt: skip

    def _in_list(self, at: Cell) -> bool:
        return self._lists is None or any(
            tab == at[0] and top <= at[1] <= bottom and left <= at[2] <= right
            for tab, top, left, bottom, right in self._lists
        )

    # -- finding ------------------------------------------------------------------------

    def where(self, cell: Cell) -> str:
        return f"{self.names[cell[0]]}!{column_letter(cell[2])}{cell[1] + 1}"

    def spots(self, check: str, value: str, wanted: str) -> list[Spot]:
        if check in TEXT_CHECKS:
            return list(self._texts(check, value, wanted))
        if check == "row height":
            return self._rows(value, wanted)
        if check == "import note":
            return list(self._notes())
        if check == "yes/no text":
            return list(self._checkboxes(value))
        if check == "unused grid":
            return list(self._spare(value))
        if check == "narrow column":
            return list(self._narrow())
        if check in LISTED:
            return list(self._to_do(check, value))
        if check in FIELD:
            return self._looks(check, value, wanted)
        return []

    def _texts(self, check: str, value: str, wanted: str) -> Iterator[Spot]:
        for at, cell in self.cells.items():
            text = cell.get("formattedValue", "")
            if "numberValue" in cell.get("effectiveValue", {}) or _is_error(cell):
                continue
            found = instances(check, value, wanted, text)
            fixed = self._fixed(cell, text) if found else ""
            if found and not fixed and self.unread:
                fixed = ("a tab is too long to be read to its end, and a formula there could "
                         "use this text. Read more with --max-rows")  # fmt: skip
            if found and not fixed and self._in_list(at):
                fixed = "a list of choices takes its values from this cell"
            for n, (start, changes, key) in enumerate(found, 1):
                where, why, here = nth(self.where(at), n, len(found)), fixed, self._anchor([at])
                new = changed(text, changes)[:1]
                if not why and new in tuple("=+-'") and new != text[:1]:
                    why = "the new text could be taken for a formula"
                if why or not changes:
                    yield Spot(where, clipped(text, start), "", (), why or UNSURE, content=key,
                               anchor=here)  # fmt: skip
                    continue
                now, then = shown(text, changes)
                edits = tuple(
                    Edit("text", _key(at), c.start, c.end, text[c.start : c.end], c.new)
                    for c in changes
                )
                yield Spot(where, now, then, edits, content=key, anchor=here)

    def _to_do(self, check: str, value: str) -> Iterator[Spot]:
        """Each cell that has something for a person to put right."""
        pattern = next((p for label, p in PATTERNS.get(check, []) if label == value), None)
        for at, cell in self.cells.items():
            text = cell.get("formattedValue", "")
            if check == "error cell":
                shows = text.strip() if _is_error(cell) else typed_error(text)
                found = [0] if shows == value else []
            else:
                found = [m.start() for m in pattern.finditer(text)] if pattern else []
            formula = cell.get("userEnteredValue", {}).get("formulaValue", "")
            for n, start in enumerate(found, 1):
                now = f"{clipped(text, start)}{f' from {clipped(formula, 0)}' if formula else ''}"
                yield Spot(nth(self.where(at), n, len(found)), now, "", (), "for you to say",
                           content=f"{self.where(at)} {text} {formula} {n}",
                           anchor=self._anchor([at]))  # fmt: skip

    @staticmethod
    def _fixed(cell: Json, text: str) -> str:
        """Why the text of this cell is not for a program to change."""
        entered = cell.get("userEnteredValue", {})
        if "formulaValue" in entered:
            return "a formula makes this text"
        if "stringValue" not in entered:
            return "this text is calculated or filled in by something else"
        if entered["stringValue"] != text:
            return "the cell shows its text in another form than it was typed"
        if "dataValidation" in cell:
            return "the cell only takes values from a list or a rule"
        if "chipRuns" in cell or "hyperlink" in cell or "pivotTable" in cell:
            return "the cell holds a link or a smart chip"
        return ""

    def _looks(self, check: str, value: str, wanted: str) -> list[Spot]:
        """Each area of cells that looks like this."""
        has = {at: self.value(check, cell, self.default) for at, cell in self.cells.items()}
        spots = []
        for region in self._regions(check, value, has):
            # A color can come from a rule or a table style. Then it is not set on the cell.
            for own in (True, False):
                cells = [
                    at
                    for at in region
                    if own
                    == (not check.endswith("color") or self._own(check, self.cells[at]) == value)
                ]
                if not cells:
                    continue
                edits = tuple(Edit(check, "|".join(map(str, area)), 0, 0, value, wanted)
                              for area in rectangles(cells))  # fmt: skip
                text = "\n".join(self.cells[at].get("formattedValue", "") for at in cells)
                why = "" if own else "the color comes from conditional formatting or a table style"
                spots.append(Spot(
                    self._places(cells), value, wanted if own else "", edits if own else (), why,
                    len(cells), text if own else f"{value} {cells}", self._anchor(cells),
                ))  # fmt: skip
        return spots

    @staticmethod
    def _regions(check: str, value: str, has: dict[Cell, str | None]) -> list[list[Cell]]:
        """The cells with this value, those next to each other together. Cells that have
        nothing to do with the check may lie between them, but no color may be missing
        between two colored ones. Cells with nothing in them are one area for each tab."""
        lines: defaultdict[tuple[str, str, int], list[Cell]] = defaultdict(list)
        for at in sorted(has):
            if has[at] is not None:
                lines[at[0], "row", at[1]].append(at)
                lines[at[0], "column", at[2]].append(at)
        parent = {at: at for at, held in has.items() if held == value}

        def top(at: Cell) -> Cell:
            while parent[at] != at:
                parent[at] = parent[parent[at]]
                at = parent[at]
            return at

        for line in lines.values():
            for a, b in itertools.pairwise(line):
                close = check != "cell color" or b[1] - a[1] + b[2] - a[2] == 1
                if a in parent and b in parent and close:
                    parent[top(b)] = top(a)
        found: defaultdict[object, list[Cell]] = defaultdict(list)
        for at in sorted(parent, key=lambda at: (int(at[0]), *at[1:])):
            found[at[0] if check == "font of empty cells" else top(at)].append(at)
        return list(found.values())

    @staticmethod
    def _anchor(cells: Sequence[Cell]) -> str:
        tab, top, left, bottom, right = rectangles(cells)[0]
        first = f"{column_letter(left)}{top + 1}"
        last = f"{column_letter(right)}{bottom + 1}"
        return f"#gid={tab}&range={first}" + (f":{last}" if last != first else "")

    def _places(self, cells: Sequence[Cell]) -> str:
        areas = []
        for tab, top, left, bottom, right in rectangles(cells):
            first, last = self.where((tab, top, left)), self.where((tab, bottom, right))
            areas.append(first if first == last else f"{first}:{last.rpartition('!')[2]}")
        return enough(areas) + starts(self.cells[cells[0]].get("formattedValue", ""))

    @staticmethod
    def value(check: str, cell: Json, default: str = "Arial") -> str | None:
        """What the reader says about the look of this cell."""
        look = cell.get("effectiveFormat", {})
        text = look.get("textFormat", {})
        filled = bool(cell.get("formattedValue", "").strip())
        if check in ("font", "font of empty cells"):
            wanted = check == "font"
            return text.get("fontFamily", default) if filled == wanted else None
        if check == "text size":
            return f"{text['fontSize']:g} pt" if filled and text.get("fontSize") else None
        if check in ("text color", "link color"):
            fits = filled and (check == "link color") == ("hyperlink" in cell)
            return from_google(text.get("foregroundColorStyle")) if fits else None
        color = from_google(look.get("backgroundColorStyle"))
        return color if color != "#ffffff" else None

    @staticmethod
    def _own(check: str, cell: Json) -> str | None:
        look = cell.get("userEnteredFormat", {})
        if check == "cell color":
            return from_google(look.get("backgroundColorStyle"))
        return from_google(look.get("textFormat", {}).get("foregroundColorStyle"))

    def _rows(self, value: str, wanted: str) -> list[Spot]:
        rows = [at for at, pixels in self.heights.items() if f"{pixels} px" == value]
        if " or " in wanted:
            return self._default_rows(rows, value, wanted.split(" or "))
        smaller = bool(wanted) and number(wanted) < number(value)
        tall = {at for at in rows if smaller and self._needs_room(at)}
        spots = []
        for chosen, why in (
            ([at for at in rows if at not in tall], ""),
            (sorted(tall), "a lower row could hide part of its text or picture"),
        ):
            for tab, first, last in _stretches(chosen):
                edits = (Edit("row height", f"{tab}|{first}|{last}", 0, 0, value, wanted),)
                said = f"{self.names[tab]}, row {first + 1}"
                said += f" to {last + 1}" if last > first else ""
                spots.append(Spot(said, value, "" if why else wanted, () if why else edits, why,
                                  last - first + 1, content=f"{tab} {first} {last}",
                                  anchor=f"#gid={tab}&range={first + 1}:{last + 1}"))  # fmt: skip
        return spots

    def _default_rows(self, rows: Sequence[tuple[str, int]], value: str, options: Sequence[str]
                      ) -> list[Spot]:  # fmt: skip
        """Google does not say what the normal height of a tab is. It is 20 or 21 pixels, and
        the rows nobody touched show which."""
        spots = []
        for tab in dict.fromkeys(tab for tab, _ in rows):
            here = Counter(f"{px} px" for (t, _), px in self.heights.items() if t == tab)
            shown = Counter({o: here[o] for o in options if here[o]}).most_common()
            clear = shown and (len(shown) == 1 or shown[0][1] >= 2 * shown[1][1])
            mine = [at for at in rows if at[0] == tab]
            if clear:
                whole, self.heights = self.heights, {at: self.heights[at] for at in mine}
                spots += self._rows(value, shown[0][0])
                self.heights = whole
            else:
                why = (
                    f"no other row of this tab shows whether {' or '.join(options)} is normal here"
                )
                spots.append(Spot(f"{self.names[tab]}, {len(mine):,} rows", value, "", (), why,
                                  len(mine), content=repr(mine),
                                  anchor=f"#gid={tab}"))  # fmt: skip
        return spots

    def _checkboxes(self, value: str) -> Iterator[Spot]:
        """A checkbox can stand for any two values. So the cells stay as they are, and only
        learn to show "X" as a tick and an empty cell as none."""
        columns: defaultdict[tuple[str, int], list[tuple[int, str]]] = defaultdict(list)
        for (tab, r, c), cell in sorted(self.cells.items(), key=_place):
            text = cell.get("formattedValue", "").strip()
            box = cell.get("dataValidation", {}).get("condition", {}).get("type") == "BOOLEAN"
            if text and not box and not _is_error(cell):
                columns[tab, c].append((r, text))
        for (tab, c), cells in columns.items():
            found = answers(cells)
            if not found or said(found) != value:
                continue
            top, bottom = found[0][0], found[-1][0]
            area = [(tab, r, c) for r in range(top, bottom + 1)]
            where = f"{self.where(area[0])}:{column_letter(c)}{bottom + 1}"
            now, here = f"{len(found)} cells say {value}", self._anchor(area)
            why, values = self._ticks(area)
            if found[0] == cells[0]:  # "X" on top can be the name of the column, or "times"
                why = "nothing above these cells says what they are about"
            content = f"{now} {[t for _, t in found]}"
            if why:
                yield Spot(where, now, "", (), why, len(found), content, here)
                continue
            ticked = values[0] if values else "TRUE"
            other = values[1] if len(values) > 1 else "FALSE" if not values else "nothing"
            then = f"checkboxes: {ticked} is a tick, {other} is none"
            edit = Edit("yes/no text", f"{tab}|{top}|{c}|{bottom}|{c}", 0, 0, value,
                        json.dumps(values, ensure_ascii=False))  # fmt: skip
            yield Spot(where, now, then, (edit,), count=len(found), content=content, anchor=here)

    def _ticks(self, area: Sequence[Cell]) -> tuple[str, list[str]]:
        """(why not, the values that stand for a tick and for none) of a column"""
        cells = [self.cells.get(at, {}) for at in area]
        entered = [cell.get("userEnteredValue", {}) for cell in cells]
        merged = merged_cells(self.sheets[area[0][0]].get("merges", []))
        if any("formulaValue" in e for e in entered):
            return "a formula fills some of these cells", []
        if any("dataValidation" in cell for cell in cells) or any(map(self._in_list, area)):
            return "these cells have a list of choices or a rule, or are one", []
        if any((r, c) in merged for _, r, c in area):
            return "some of these cells are merged", []
        filled = [e for e in entered if e]
        if all("boolValue" in e for e in filled):
            empty = "" if len(filled) == len(cells) else "some of these cells are empty"
            return empty, []
        texts = {e.get("stringValue") for e in filled}
        if any(not isinstance(t, str) or t != t.strip() for t in texts):
            return "the cells hold different kinds of values", []
        words = {str(t) for t in texts}
        ticks = sorted(w for w in words if w.lower() in YES)
        crosses = sorted(w for w in words if w.lower() in NO)
        if len(ticks) != 1 or len(crosses) > 1 or len(ticks) + len(crosses) != len(words):
            return "there is no single word for yes and no single word for no", []
        if words & {"+"} or any(w.lower() in ("true", "false") for w in words):
            return "Google would take these signs for something else", []
        if crosses and len(filled) != len(cells):
            return "some of these cells are empty, which is neither yes nor no", []
        return "", ticks + crosses

    def _narrow(self) -> Iterator[Spot]:
        for tab, sheet in self.sheets.items():
            rows: defaultdict[int, dict[int, Json]] = defaultdict(dict)
            for (t, r, c), cell in self.cells.items():
                if t == tab:
                    rows[r][c] = cell
            table = [rows[r] for r in range(max(rows, default=-1) + 1)]
            merged = merged_cells(sheet.get("merges", []))
            for r, c, text, width, needs in narrow_columns(table, self.widths[tab], merged):
                at, now = (tab, r, c), f"{width} px for “{clipped(text, 0)}”"
                why = "a column this wide may not be what you want" if needs > 400 else ""
                edit = Edit("narrow column", f"{tab}|{c}", 0, 0, f"{width} px", f"{needs} px")
                yield Spot(self.where(at), now, "" if why else f"about {needs} px",
                           () if why else (edit,), why, content=now,
                           anchor=self._anchor([at]))  # fmt: skip

    # Empty rows and columns after the data. Only what is certain to be unused is deleted.

    def _spare(self, value: str) -> Iterator[Spot]:
        side = "ROWS" if value == "empty rows" else "COLUMNS"
        for tab, title in self.names.items():
            size, seen, start = self._used(tab, side)
            if size - seen < 1 or seen == 0:
                continue  # nothing to delete, or a tab with nothing in it at all
            why = (
                self._why_not_trim(tab, side, start)
                if start < size
                else (self._why_kept(tab, side))
            )
            count = size - start if not why else size - seen
            what = value if count > 1 else value[:-1]
            if side == "ROWS":
                where = f"{title}, row {size - count + 1:,} to {size:,}"
            else:
                first = column_letter(size - count)
                where = f"{title}, column {first} to {column_letter(size - 1)}"
            now, content = f"{count:,} {what} after the data", f"{tab} {side}"
            if why:
                yield Spot(where, now, "", (), why, count, content, f"#gid={tab}")
                continue
            edit = Edit("unused grid", f"{tab}|{side}|{start}|{size}", 0, 0, value, "")
            yield Spot(where, now, f"deleted: the tab ends after {start:,}", (edit,),
                       count=count, content=content, anchor=f"#gid={tab}")  # fmt: skip

    def _why_kept(self, tab: str, side: str) -> str:
        """Why not one of the empty rows or columns can go."""
        last = self._used(tab, side)[0] - 1
        if any(at[0] == tab and _index(at, side) == last and _matters(cell)
               for at, cell in self.cells.items()):  # fmt: skip
            return "these cells are empty but have a color, a border, a note or a rule"
        way = "Row" if side == "ROWS" else "Column"
        if any(m.get(f"end{way}Index", 0) > last for m in self.sheets[tab].get("merges", [])):
            return "merged cells reach to the end"
        return f"Google keeps one {way.lower()} after those that are frozen"

    def _used(self, tab: str, side: str) -> tuple[int, int, int]:
        """(rows there are, rows with content, rows to keep), or the same for columns"""
        way = "row" if side == "ROWS" else "column"
        sheet, grid = self.sheets[tab], self.sheets[tab]["properties"].get("gridProperties", {})
        seen = keep = 0
        for at, cell in self.cells.items():
            if at[0] != tab:
                continue
            if cell.get("formattedValue", "").strip() or "userEnteredValue" in cell:
                seen = max(seen, _index(at, side) + 1)
            if _matters(cell):
                keep = max(keep, _index(at, side) + 1)
        ends = [m.get(f"end{way.capitalize()}Index", 0) for m in sheet.get("merges", [])]
        frozen = grid.get(f"frozen{way.capitalize()}Count", 0)  # one more has to stay
        return grid.get(f"{way}Count", 0), seen, max(seen, keep, *ends, frozen + bool(frozen), 1)

    def _why_not_trim(self, tab: str, side: str, start: int) -> str:
        sheet, way = self.sheets[tab], "Row" if side == "ROWS" else "Column"
        if self.unread:
            return "a tab is too long to be read to its end, and could need these cells"
        if self.connected:
            return "it is connected to data outside, which can need these cells"
        if sheet.get("charts") or sheet.get("slicers"):
            return "a chart or slicer lies on this tab, and could lie over these cells"

        if self.marked[tab, side] >= start:
            return "another program put a mark on these cells"

        def beyond(area: Json) -> bool:
            if str(area.get("sheetId", 0)) != tab or area.get("dimension", side) != side:
                return False
            end = "endIndex" if "dimension" in area else f"end{way}Index"
            return int(area.get(end, start + 1)) > start

        groups = sheet.get(f"{way.lower()}Groups", [])
        if any(g.get("range", {}).get("endIndex", start + 1) > start for g in groups):
            return "a group reaches into these cells"
        for own, other in self.sheets.items():
            for key, what in STRUCTURES.items():
                if key.endswith("Groups"):
                    continue
                held = other.get(key, [])
                for thing in held if isinstance(held, list) else [held]:
                    where = "" if own == tab else f" on the tab '{self.names[own]}'"
                    areas = list(_areas(thing))
                    if any(map(beyond, areas)):
                        return f"{what}{where} reaches into these cells"
                    # A formula in a rule moves along with each cell that the rule is for.
                    size = max((a.get(f"end{way}Index", 0) - a.get(f"start{way}Index", 0) - 1
                                for a in areas), default=0)  # fmt: skip
                    if any(self._reaches(f, own, tab, side, start - max(size, 0))
                           for f in _formulas(thing)):  # fmt: skip
                        return f"the formula of {what}{where} names these cells"
        for name in self.named:
            if beyond(name.get("range", {})):
                return f"the named range '{name.get('name')}' reaches into these cells"
        if self._lists is None:
            return "a list of choices takes its values from an area that can't be told"
        ends = [a[3] if side == "ROWS" else a[4] for a in self._lists if a[0] == tab]
        if any(start <= end < 10**7 for end in ends):
            return "a list of choices takes its values from these cells"
        for at, cell in self.cells.items():
            formula = cell.get("userEnteredValue", {}).get("formulaValue", "")
            if formula and self._reaches(formula, at[0], tab, side, start):
                return f"the formula in {self.where(at)} counts or names these cells"
            if formula and at[0] == tab and _spills(formula, self.areas):
                return f"the formula in {self.where(at)} may need these cells for its results"
            values = cell.get("dataValidation", {}).get("condition", {}).get("values", [])
            if any(self._reaches(v.get("userEnteredValue", ""), at[0], tab, side, start)
                   for v in values):  # fmt: skip
                return f"the rule for {self.where(at)} names these cells"
            if "pivotTable" in cell and at[0] == tab:
                return f"the pivot table in {self.where(at)} can grow into these cells"
            source = cell.get("pivotTable", {}).get("source")
            if source and beyond(source):
                return f"the pivot table in {self.where(at)} reads these cells"
        return ""

    def _reaches(self, formula: str, own: str, tab: str, side: str, start: int) -> bool:
        """Does this formula name a cell at or after ``start``, or could its result depend on
        how many there are? Open areas such as A2:A end wherever the tab does."""
        if not formula.startswith("="):
            return False
        if _BY_POSITION.search(formula):
            return True
        bare = _bare(formula)
        plain = {c.upper() for c in _CALLS.findall(bare)} <= _IGNORE_EMPTY and "{" not in bare
        for m in _REFERENCE.finditer(bare):
            if not (m[2] or m[3]) or (not (m[2] and m[3]) and not (m[4] or m[5])):
                continue  # a word, a number, or nothing
            title = (m[1] or "").strip("'").replace("''", "'")
            if (title or self.names[own]).casefold() != self.names[tab].casefold():
                continue
            if not plain and not (m[5] if side == "ROWS" else m[4]) and ":" in m[0]:
                return True
            if side == "ROWS":
                ends = [int(r) - 1 for r in (m[3], m[5]) if r]
            else:
                ends = [_column(c) for c in (m[2], m[4]) if c]
            if ends and max(ends) >= start:
                return True
        return False

    def _needs_room(self, at: tuple[str, int]) -> bool:
        if not hasattr(self, "_roomy"):
            self._roomy = {
                (tab, r)
                for (tab, r, _), cell in self.cells.items()
                if "\n" in cell.get("formattedValue", "")
                or cell.get("effectiveFormat", {}).get("wrapStrategy") == "WRAP"
                or cell.get("effectiveFormat", {}).get("textFormat", {}).get("fontSize", 10) > 11
                or "IMAGE(" in cell.get("userEnteredValue", {}).get("formulaValue", "").upper()
            }
        return at in self._roomy

    def _notes(self) -> Iterator[Spot]:
        for at, cell in self.cells.items():
            note = cell.get("note", "")
            if IMPORT_NOTE not in note.lower():
                continue
            left = _without_import(note)
            if IMPORT_NOTE not in left.lower():
                edit = Edit("import note", _key(at), 0, 0, note, left)
                yield Spot(self.where(at), note, left or "(no note)", (edit,), content=note,
                           anchor=self._anchor([at]))  # fmt: skip
            else:
                why = "it is not clear where the import's own words end"
                yield Spot(self.where(at), clipped(note, 0), "", (), why, content=note,
                           anchor=self._anchor([at]))  # fmt: skip

    # -- what will be -------------------------------------------------------------------

    @property
    def fingerprint(self) -> str:
        return self.expected([])

    def _after(self, edits: Iterable[Edit]) -> dict[Cell, Json]:
        cells, edits = dict(self.cells), list(edits)
        texts: defaultdict[Cell, list[Change]] = defaultdict(list)
        for e in edits:
            if e.what == "text":
                texts[_cell(e.at)].append(Change(e.start, e.end, e.after))
            elif e.what == "import note":
                bare = {k: v for k, v in cells[_cell(e.at)].items() if k != "note"}
                cells[_cell(e.at)] = bare | ({"note": e.after} if e.after else {})
            elif e.what == "yes/no text":
                for at in _area(e.at):
                    cells[at] = cells.get(at, {}) | {"dataValidation": _checkbox(e.after)}
            elif e.what in FIELD:
                for at in _area(e.at):
                    cell = copy.deepcopy(cells[at])
                    look = cell.setdefault("userEnteredFormat", {})
                    *above, last = FIELD[e.what].split(".")
                    for part in above:
                        look = look.setdefault(part, {})
                    look.pop(last, None)
                    if e.after:
                        look[last] = self._set(e)
                    cells[at] = cell
        for at, changes in texts.items():
            gone = ("userEnteredValue", "textFormatRuns")
            rest = {k: v for k, v in cells[at].items() if k not in gone}
            cells[at] = rest | _rewritten(cells[at], changes)
        for tab, side, start, _ in _trims(edits):
            cells = {at: v for at, v in cells.items() if at[0] != tab or _index(at, side) < start}
        return cells

    @staticmethod
    def _set(e: Edit) -> Any:
        if e.what == "text size":
            return number(e.after)
        return rgb(e.after) if e.what.endswith("color") else e.after

    def expected(self, edits: Iterable[Edit]) -> str:
        """Row heights are left out: Google fits them to the text by itself. An edit of a
        height is checked on its own, with ``holds``."""
        edits = list(edits)
        after = sorted(self._after(edits).items(), key=_place)
        rows = [[*at, *_entered(cell)] for at, cell in after]
        rest = copy.deepcopy(self.rest)
        for tab, side, start, _ in _trims(edits):
            next(r for r in rest if r[0] == tab)[2 if side == "ROWS" else 3] = start
        return digest([rest, self.structures, [r for r in rows if any(r[3:])]])

    def holds(self, edits: Iterable[Edit]) -> bool:
        for e in edits:
            if e.what == "row height":
                tab, first, last = e.at.split("|")
                many = self.sheets[tab]["properties"]["gridProperties"].get("rowCount", 0)
                for r in range(int(first), min(int(last) + 1, many)):  # the rest was deleted
                    if f"{self.heights.get((tab, r))} px" != e.before:
                        return False
            elif e.what == "text":
                text = self.cells.get(_cell(e.at), {}).get("userEnteredValue", {})
                if text.get("stringValue", "")[e.start : e.end] != e.before:
                    return False
            elif e.what == "import note":
                if self.cells.get(_cell(e.at), {}).get("note") != e.before:
                    return False
            elif e.what == "narrow column":
                tab, column = e.at.split("|")
                if f"{self.widths[tab].get(int(column))} px" != e.before:
                    return False
            elif e.what == "unused grid":
                ((tab, side, start, size),) = _trims([e])
                there, _, keep = self._used(tab, side)
                if (there, keep) != (size, start) or self._why_not_trim(tab, side, start):
                    return False
            elif e.what == "yes/no text":
                cells = [self.cells.get(at, {}) for at in _area(e.at)]
                texts = [(0, t) for c in cells if (t := c.get("formattedValue", "").strip())]
                if said(texts) != e.before or any("dataValidation" in c for c in cells):
                    return False
            elif any(self.value(e.what, self.cells.get(at, {}), self.default) != e.before
                     for at in _area(e.at)):  # fmt: skip
                return False
        return True

    # What formulas give. A result is compared exactly as Google gives it: every space, every
    # character, its type and its error. Only one kind of change is expected: a formula that does
    # nothing but show a changed text has to show exactly the new one.

    def _formula(self, at: Cell) -> str:
        return str(self.cells.get(at, {}).get("userEnteredValue", {}).get("formulaValue", ""))

    def _gives(self) -> dict[Cell, Any]:
        """Every result of a formula, also in the cells next to it that it fills."""
        return {
            at: [cell.get("effectiveValue", {}), cell.get("hyperlink", "")]
            for at, cell in self.cells.items()
            if "formulaValue" in cell.get("userEnteredValue", {})
            or ("userEnteredValue" not in cell and "effectiveValue" in cell)
        }

    def _shows(self, at: Cell, new: dict[Cell, str], deep: int = 0) -> str | None:
        """The text in a cell once the cells in ``new`` have theirs. None: it is not certain."""
        if at in new:
            return new[at]
        value = self.cells.get(at, {}).get("effectiveValue", {})
        pieces = self._pieces(at)
        if pieces is not None and deep < _DEEPEST:
            texts = [p if isinstance(p, str) else self._shows(p, new, deep + 1) for p in pieces]
            return None if None in texts else "".join(t for t in texts if t is not None)
        whole = value.get("numberValue")
        if whole is not None:
            return str(int(whole)) if whole == int(whole) and abs(whole) < 10**10 else None
        return value.get("stringValue", "") if value.keys() <= {"stringValue"} else None

    def _pieces(self, at: Cell) -> list[str | Cell] | None:
        """The texts and cells that a formula puts one after the other, if it does only that."""
        formula = self._formula(at)
        joined = _JOINED.fullmatch(formula)
        body, between = (joined[1], ",;") if joined else (formula[1:], "&")
        found: list[str | Cell] = []
        start = 0
        while m := _PIECE.match(body, start):
            if m[3] is None:
                found.append(m[1].replace('""', '"'))
            else:
                title = m[2].strip("'").replace("''", "'") if m[2] else self.names[at[0]]
                tab = next((t for t, n in self.names.items() if n.casefold() == title.casefold()),
                           None)  # fmt: skip
                if tab is None:
                    return None
                found.append((tab, int(m[4]) - 1, _column(m[3])))
            if m.end() == len(body):
                return found
            if body[m.end()] not in between:
                return None
            start = m.end() + 1
        return None

    def _foretold(self, edits: Sequence[Edit]) -> dict[Cell, Any]:
        """What every formula has to give after these edits."""
        after = self._after([e for e in edits if e.what == "text"])
        new = {at: after[at].get("userEnteredValue", {}).get("stringValue", "")
               for at in {_cell(e.at) for e in edits if e.what == "text"}}  # fmt: skip
        found = self._gives()
        for at, (value, link) in found.items() if new else ():
            # Only if the formula is understood well enough to tell what it gives now.
            if (
                "stringValue" in value
                and self._pieces(at) is not None
                and self._shows(at, {}) == value["stringValue"]
            ):
                shown = self._shows(at, new)
                if shown is not None:
                    found[at] = [{"stringValue": shown}, link]
        return found

    def _changing(self, at: Cell) -> bool:
        return bool(CHANGING.search(_bare(self._formula(at))))

    def _steady(self, results: dict[Cell, Any], edits: Sequence[Edit]) -> str:
        """Clocks, random numbers and what follows from them are left out, unless one could
        depend on these edits."""
        passing = {at for at in results if self._changing(at)}
        passing |= self._followers(passing)
        if passing:
            passing -= self._followers({_cell(e.at) for e in edits if e.what == "text"})
        fixed = {at: r for at, r in results.items() if at not in passing}
        return digest([[*at, r] for at, r in sorted(fixed.items(), key=_place)])

    def _telling(self, edits: Iterable[Edit]) -> list[Edit]:
        """The edits that a formula could notice. CELL can ask for the width of a column."""
        asks = any(re.search(r"\bCELL\(", self._formula(at), re.I) for at in self.cells)
        return [e for e in edits if asks or e.what in ("text", "unused grid")]

    def foretold(self, edits: Iterable[Edit]) -> str:
        """Stands for the results that formulas have to give after these edits, or ""."""
        edits = self._telling(edits)
        return self._steady(self._foretold(edits), edits) if edits else ""

    def results(self, edits: Iterable[Edit] = ()) -> str:
        """Stands for what the formulas give, to be compared with what was foretold."""
        return self._steady(self._gives(), list(edits))

    def side_effects(self, before: Book, edits: Iterable[Edit], always: bool = False
                     ) -> list[str]:  # fmt: skip
        """The cells in which a formula gives something that these edits do not account for.
        A clock or a random number may go on, and so may what only follows from one."""
        edits = before._telling(edits)
        if not edits and not always:
            return []
        wanted, old, now = before._foretold(edits), before._gives(), self._gives()
        odd = {at for at in wanted.keys() | now.keys() if wanted.get(at) != now.get(at)}
        if not odd:
            return []
        ours = {_cell(e.at) for e in edits if e.what == "text"}
        ours |= {at for at in now if old.get(at) != now[at]} - odd
        passing = {at for at in odd if self._changing(at)}
        passing |= self._followers(passing, odd)
        passing -= self._followers(ours | (odd - passing), passing)
        return [
            self.where(at) for at in sorted(odd - passing, key=lambda at: (int(at[0]), *at[1:]))
        ]

    def _reads(self, at: Cell) -> list[tuple[str, int, int, int, int]] | None:
        """The areas that the formula in this cell names. None: that can't be told."""
        bare = _bare(self._formula(at))
        words = {w.casefold() for w in re.findall(r"[^\W\d][\w.]*", bare)}
        if not bare or "[" in bare or _BY_POSITION.search(bare) or words & self.areas:
            return None
        found, far = [], 10**8
        for m in _REFERENCE.finditer(bare):
            if not (m[2] or m[3]):
                continue
            title = (m[1] or "").strip("'").replace("''", "'") or self.names[at[0]]
            left, right = _column(m[2]) if m[2] else 0, _column(m[4]) if m[4] else None
            top, bottom = int(m[3] or 1) - 1, int(m[5]) - 1 if m[5] else None
            if ":" not in m[0]:
                right, bottom = left if m[2] else far, top if m[3] else far
            right, bottom = far if right is None else right, far if bottom is None else bottom
            found.append((title.casefold(), min(top, bottom), min(left, right),
                          max(top, bottom), max(left, right)))  # fmt: skip
        return found

    @cached_property
    def _readers(self) -> tuple[set[Cell], dict[Any, set[Cell]], dict[Any, set[Cell]]]:
        """Which formulas could read a cell: those that could read any, by single cell, and
        by area where that is large."""
        anything: set[Cell] = set()
        single: defaultdict[Any, set[Cell]] = defaultdict(set)
        large: defaultdict[Any, set[Cell]] = defaultdict(set)
        for at in self._gives():
            areas = self._reads(at)
            if areas is None:
                anything.add(at)
            for area in areas or ():
                title, top, left, bottom, right = area
                if (bottom - top + 1) * (right - left + 1) > SMALL:
                    large[area].add(at)
                    continue
                for r in range(top, bottom + 1):
                    for c in range(left, right + 1):
                        single[title, r, c].add(at)
        return anything, single, large

    def _followers(self, cells: set[Cell], within: set[Cell] | None = None) -> set[Cell]:
        """The formulas whose result could depend on one of these cells, also through others."""
        if not cells:
            return set()
        anything, single, large = self._readers
        left = dict(large)
        found: set[Cell] = set()
        news, first = set(cells), True
        while news:
            hit = set(anything) if first else set()
            first = False
            places = [(self.names[tab].casefold(), r, c) for tab, r, c in news]
            for place in places:
                hit |= single.get(place, set())
            for area in [k for k in left if any(
                    t == k[0] and k[1] <= r <= k[3] and k[2] <= c <= k[4]
                    for t, r, c in places)]:  # fmt: skip
                hit |= left.pop(area)
            news = (hit if within is None else hit & within) - found
            found |= news
        return found

    def texts(self, edits: Iterable[Edit], after: bool = False) -> dict[str, str]:
        """The cells that get another text, with what is in them now, or ``after``."""
        found, edits = {}, [e for e in edits if e.what == "text"]
        cells = self._after(edits) if after else self.cells
        for at in (_cell(e.at) for e in edits):
            title, _, cell = self.where(at).rpartition("!")
            quoted = "'" + title.replace("'", "''") + "'"
            value = cells[at].get("userEnteredValue", {})
            found[f"{quoted}!{cell}"] = value.get("stringValue", "")
        return found

    def requests(self, edits: Iterable[Edit]) -> list[Json]:
        edits = list(edits)
        result: list[Json] = []
        after = self._after([e for e in edits if e.what == "text"])
        for at in dict.fromkeys(_cell(e.at) for e in edits if e.what == "text"):
            keys = ("userEnteredValue", "textFormatRuns")  # Google forgets the second otherwise
            value = {k: after[at][k] for k in keys if k in after[at]}
            result.append(_cells(at, value, "userEnteredValue,textFormatRuns"))
        for e in edits:
            if e.what == "import note":
                note = {"note": e.after} if e.after else {}
                result.append(_cells(_cell(e.at), note, "note"))
            elif e.what == "yes/no text":
                result.append({"setDataValidation": {
                    "range": _grid(e.at), "rule": _checkbox(e.after)}})  # fmt: skip
            elif e.what == "narrow column":
                tab, column = map(int, e.at.split("|"))
                result.append({"updateDimensionProperties": {
                    "range": {"sheetId": tab, "dimension": "COLUMNS", "startIndex": column,
                              "endIndex": column + 1},
                    "properties": {"pixelSize": int(number(e.after))},
                    "fields": "pixelSize"}})  # fmt: skip
            elif e.what == "row height":
                tab, first, last = map(int, e.at.split("|"))
                grid = self.sheets[str(tab)]["properties"].get("gridProperties", {})
                last = min(last, grid.get("rowCount", last + 1) - 1)  # the rest was deleted
                result.append({"updateDimensionProperties": {
                    "range": {"sheetId": tab, "dimension": "ROWS", "startIndex": first,
                              "endIndex": last + 1},
                    "properties": {"pixelSize": int(number(e.after))},
                    "fields": "pixelSize"}})  # fmt: skip
            elif e.what in FIELD:
                look: Json = {}
                if e.after:
                    look = {FIELD[e.what].rpartition(".")[2]: self._set(e)}
                    if "." in FIELD[e.what]:
                        look = {"textFormat": look}
                result.append({"repeatCell": {
                    "range": _grid(e.at), "cell": {"userEnteredFormat": look},
                    "fields": f"userEnteredFormat.{FIELD[e.what]}"}})  # fmt: skip
        for sheet, side, start, size in _trims(edits):  # last, or the others miss their cells
            result.append({"deleteDimension": {"range": {
                "sheetId": int(sheet), "dimension": side, "startIndex": start,
                "endIndex": size}}})  # fmt: skip
        return result

    def undo(self, edits: Iterable[Edit]) -> list[Json]:
        """Requests that put the texts back as they are in this model."""
        result = []
        for at in dict.fromkeys(_cell(e.at) for e in edits if e.what == "text"):
            keys = ("userEnteredValue", "textFormatRuns")
            value = {k: self.cells[at][k] for k in keys if k in self.cells[at]}
            result.append(_cells(at, value, ",".join(keys)))
        return result


def _structure(thing: Any) -> Any:
    """What stays the same. The name of a table's column is the text of a cell."""
    if isinstance(thing, dict):
        return {k: _structure(v) for k, v in thing.items() if k != "columnName"}
    return [_structure(v) for v in thing] if isinstance(thing, list) else thing


def _areas(thing: Any, key: str = "") -> Iterator[Json]:
    """Every area of cells that is named anywhere in this."""
    if isinstance(thing, list):
        for v in thing:
            yield from _areas(v, key)
    elif isinstance(thing, dict):
        if (key in _NAMED_AREA or thing) and thing.keys() <= _AREA | {
            "dimension", "startIndex", "endIndex"}:  # fmt: skip
            yield thing
        else:
            for k, v in thing.items():
                yield from _areas(v, k)


def _formulas(thing: Any, key: str = "") -> Iterator[str]:
    if isinstance(thing, dict):
        for k, v in thing.items():
            yield from _formulas(v, k)
    elif isinstance(thing, list):
        for v in thing:
            yield from _formulas(v, key)
    elif isinstance(thing, str) and thing.startswith("="):
        yield thing


def _without_import(note: str) -> str:
    lines = []
    for line in note.split("\n"):
        left = METADATA.sub(lambda m: " " if m.start() and m.end() < len(m.string) else "", line)
        if left or left == line:
            lines.append(left)
    return "\n".join(lines).strip()


def _bare(formula: str) -> str:
    """Without the texts in it. The name of a tab can have quotation marks too."""
    return _QUOTED.sub(lambda m: m[0] if m[0][0] == "'" else '""', formula)


def _spills(formula: str, areas: set[str]) -> bool:
    """Could it fill more cells than its own? Yes, if in the end it gives an area."""
    bare = re.sub(r"'(?:[^']|'')*'", "tab", _bare(formula))
    if "{" in bare or not {c.upper() for c in _CALLS.findall(bare)} <= _ONE_CELL:
        return True
    while m := _INNERMOST.search(bare):
        given = f" {m[2]} " if not m[1] or m[1].upper() in _HANDS_ON else "0"
        bare = bare[: m.start()] + given + bare[m.end() :]
    words = {w.casefold() for w in re.findall(r"[^\W\d][\w.]*", bare)}
    return ":" in bare or bool(words & areas)


def _index(at: Cell, side: str) -> int:
    return at[1] if side == "ROWS" else at[2]


def _place(item: tuple[Cell, Any]) -> tuple[int, int, int]:
    (tab, row, column), _ = item
    return int(tab), row, column


def _trims(edits: Iterable[Edit]) -> Iterator[tuple[str, str, int, int]]:
    """(tab, ROWS or COLUMNS, the first that goes, how many there were)"""
    for e in edits:
        if e.what == "unused grid":
            tab, side, start, size = e.at.split("|")
            yield tab, side, int(start), int(size)


def _checkbox(values: str) -> Json:
    condition: Json = {"type": "BOOLEAN"}
    if named := json.loads(values):
        condition["values"] = [{"userEnteredValue": v} for v in named]
    return {"condition": condition, "strict": True, "showCustomUi": True}


def _matters(cell: Json) -> bool:
    """Would anyone miss this cell? A font on an empty cell is not seen."""
    look = cell.get("userEnteredFormat", {})
    shown = cell.get("effectiveFormat", {}).get("backgroundColorStyle")  # also a rule's color
    fills = [f for f in (look.get("backgroundColorStyle"), shown) if f]
    colored = any(
        from_google(f) != "#ffffff" and f.get("themeColor") != "BACKGROUND" for f in fills
    )
    keys = ("userEnteredValue", "note", "dataValidation", "pivotTable", "chipRuns")
    return (
        colored
        or bool(look.get("borders"))
        or bool(look.get("numberFormat"))
        or any(k in cell for k in keys)
        or bool(cell.get("formattedValue", ""))
    )


def _is_error(cell: Json) -> bool:
    return "errorValue" in cell.get("effectiveValue", {})


def _column(letters: str) -> int:
    n = 0
    for letter in letters.upper():
        n = n * 26 + ord(letter) - 64
    return n - 1


def _key(at: Cell) -> str:
    return "|".join(map(str, at))


def _cell(key: str) -> Cell:
    tab, row, column = key.split("|")
    return tab, int(row), int(column)


def _area(key: str) -> Iterator[Cell]:
    tab, *edges = key.split("|")
    top, left, bottom, right = map(int, edges)
    for r in range(top, bottom + 1):
        for c in range(left, right + 1):
            yield tab, r, c


def _grid(key: str) -> Json:
    tab, top, left, bottom, right = map(int, key.split("|"))
    return {"sheetId": tab, "startRowIndex": top, "endRowIndex": bottom + 1,
            "startColumnIndex": left, "endColumnIndex": right + 1}  # fmt: skip


def _cells(at: Cell, value: Json, fields: str) -> Json:
    start = {"sheetId": int(at[0]), "rowIndex": at[1], "columnIndex": at[2]}
    return {"updateCells": {"start": start, "rows": [{"values": [value]}], "fields": fields}}


def _rewritten(cell: Json, changes: Sequence[Change]) -> Json:
    """The new text, with the pieces of another look where they belong."""
    text = cell["userEnteredValue"]["stringValue"]
    if not changed(text, changes):
        return {}  # an empty text is no text
    new: Json = {"userEnteredValue": {"stringValue": changed(text, changes)}}
    if "textFormatRuns" in cell:
        runs = []
        for run in cell["textFormatRuns"]:
            start = run.get("startIndex", 0)
            by = sum(units(c.new) - units(text[c.start : c.end]) for c in changes
                     if units(text[: c.end]) <= start)  # fmt: skip
            moved = {k: v for k, v in run.items() if k != "startIndex"}
            runs.append(moved | ({"startIndex": start + by} if start + by else {}))
        # A piece that is gone has no look any more: the last one that starts there counts.
        kept = {r.get("startIndex", 0): r for r in runs}
        length = units(changed(text, changes))
        new["textFormatRuns"] = [r for at, r in kept.items() if at < length]
    return new


def _entered(cell: Json) -> list[Any]:
    """What someone put into a cell. Google also returns each color in an older form."""
    runs = [{"startIndex": r.get("startIndex", 0), "format": _look(r.get("format", {}))}
            for r in cell.get("textFormatRuns", [])]  # fmt: skip
    return [
        cell.get("userEnteredValue"), cell.get("note"), runs, _choices(cell),
        cell.get("pivotTable"), cell.get("chipRuns"), _look(cell.get("userEnteredFormat", {})),
    ]  # fmt: skip


def _choices(cell: Json) -> Any:
    """For a checkbox only what it stands for. Google fills in the rest as it likes."""
    rule = cell.get("dataValidation")
    if rule and rule.get("condition", {}).get("type") == "BOOLEAN":
        return ["checkbox", rule["condition"].get("values", [])]
    return rule


def _look(look: Any) -> Any:
    if not isinstance(look, dict):
        return look
    result = {}
    for key, value in look.items():
        if key in ("backgroundColor", "foregroundColor", "color") and "Style" not in key:
            continue
        value = from_google(value) or value if key.endswith("ColorStyle") else _look(value)
        if value not in (None, {}, []):
            result[key] = value
    return result


def rectangles(cells: Iterable[Cell]) -> list[tuple[str, int, int, int, int]]:
    """The cells as few areas: (tab, top, left, bottom, right). No other cell is in them."""
    columns: defaultdict[tuple[str, int], list[int]] = defaultdict(list)
    for tab, row, column in cells:
        columns[tab, column].append(row)
    open_: dict[tuple[str, int, int], tuple[int, int]] = {}  # (tab, top, bottom): (left, right)
    done: list[tuple[str, int, int, int, int]] = []
    for (tab, column), rows in sorted(columns.items()):
        rows.sort()
        first = 0
        for i in range(1, len(rows) + 1):
            if i < len(rows) and rows[i] == rows[i - 1] + 1:
                continue
            key = (tab, rows[first], rows[i - 1])
            first = i
            left, right = open_.get(key, (column, column - 1))
            if right != column - 1:
                done.append((tab, key[1], left, key[2], right))
                left = column
            open_[key] = (left, column)
    done += [(tab, top, left, bottom, right) for (tab, top, bottom), (left, right) in open_.items()]
    return sorted(done)


def _stretches(rows: Iterable[tuple[str, int]]) -> list[tuple[str, int, int]]:
    return [(tab, top, bottom) for tab, top, _, bottom, _ in
            rectangles((tab, row, 0) for tab, row in rows)]  # fmt: skip
