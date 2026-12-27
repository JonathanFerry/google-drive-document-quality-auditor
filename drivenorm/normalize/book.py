"""One Google spreadsheet, for changing it. See models.py for what a model does.

Google offers no way to say "only if nobody changed it since" for a spreadsheet. So each
request names single cells, and the whole file is compared before and after.
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from drivenorm.colors import from_google
from drivenorm.normalize.models import (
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
from drivenorm.normalize.words import TEXT_CHECKS, Change, changed, replacements
from drivenorm.readers.cells import IMPORT_NOTE, column_letter
from drivenorm.text import PATTERNS

TAB_FIELDS = (
    "properties.defaultFormat.textFormat.fontFamily,"
    "sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount,"
    "frozenRowCount,frozenColumnCount)),merges)"
)
_LOOK = "backgroundColorStyle,textFormat(fontFamily,fontSize,foregroundColorStyle)"
CELL_FIELDS = (
    "sheets(properties.title,data(startRow,rowMetadata.pixelSize,rowData.values("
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
    "cell color": "backgroundColorStyle",
}
Cell = tuple[str, int, int]  # tab ID, row, column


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
        self.rest: list[Any] = []
        for sheet in book.get("sheets", []):
            props = sheet.get("properties", {})
            title, tab = props.get("title", ""), str(props.get("sheetId", 0))
            self.names[tab] = title
            grid = props.get("gridProperties", {})
            self.rest.append([tab, title, grid.get("rowCount"), grid.get("columnCount"),
                              sheet.get("merges", []), grid.get("frozenRowCount", 0),
                              grid.get("frozenColumnCount", 0)])  # fmt: skip
            data = tabs.get(title, {})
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
        if check in FIELD:
            return self._looks(check, value, wanted)
        return []

    def _texts(self, check: str, value: str, wanted: str) -> Iterator[Spot]:
        for at, cell in self.cells.items():
            text = cell.get("formattedValue", "")
            if "numberValue" in cell.get("effectiveValue", {}) or _is_error(cell):
                continue
            sure, unsure = replacements(check, value, wanted, text)
            if not sure and not unsure:
                continue
            why = self._fixed(cell, text)
            if not why and self._in_list(at):
                why = "a list of choices takes its values from this cell"
            if not why and changed(text, sure)[:1] in tuple("=+-'") and sure[:1]:
                same = changed(text, sure)[:1] == text[:1]
                why = "" if same else "the new text could be taken for a formula"
            if sure and not why:
                now, then = shown(text, sure)
                edits = tuple(
                    Edit("text", _key(at), c.start, c.end, text[c.start : c.end], c.new)
                    for c in sure
                )
                yield Spot(self.where(at), now, then, edits, count=len(sure), content=text)
            left = [start for start, _ in unsure] + ([c.start for c in sure] if why else [])
            if left:
                why = why or UNSURE
                yield Spot(self.where(at), clipped(text, min(left)), "", (), why, len(left), text)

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
        good: list[Cell] = []
        bad: list[Cell] = []
        for at, cell in self.cells.items():
            if self.value(check, cell, self.default) != value:
                continue
            # A color can come from a rule or a table style. Then it is not set on the cell.
            own = check not in ("text color", "cell color") or self._own(check, cell) == value
            (good if own else bad).append(at)
        spots = []
        if good:
            edits = tuple(
                Edit(check, "|".join(map(str, area)), 0, 0, value, wanted)
                for area in rectangles(good)
            )
            text = "\n".join(self.cells[at].get("formattedValue", "") for at in good)
            spots.append(Spot(self._places(good), value, wanted, edits, count=len(good),
                              content=text))  # fmt: skip
        if bad:
            why = "the color comes from conditional formatting or a table style"
            spots.append(Spot(self._places(bad), value, "", (), why, len(bad),
                              f"{value} {sorted(bad)}"))  # fmt: skip
        return spots

    def matching(self, check: str, value: str) -> list[str]:
        """Every cell that has something for a person to put right."""
        pattern = next((p for label, p in PATTERNS.get(check, []) if label == value), None)
        return [
            f"{self.where(at)} {cell.get('formattedValue', '')} {cell.get('userEnteredValue')}"
            for at, cell in self.cells.items()
            if (check == "error cell" and _is_error(cell))
            or (pattern and pattern.search(cell.get("formattedValue", "")))
        ]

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
        if check == "text color":
            return from_google(text.get("foregroundColorStyle")) if filled else None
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
        smaller = bool(wanted) and number(wanted) < number(value)
        tall = {at for at in rows if smaller and self._needs_room(at)}
        spots = []
        for chosen, why in (
            ([at for at in rows if at not in tall], ""),
            (sorted(tall), "a lower row could hide part of its text or picture"),
        ):
            if not chosen:
                continue
            edits = tuple(
                Edit("row height", f"{tab}|{first}|{last}", 0, 0, value, wanted)
                for tab, first, last in _stretches(chosen)
            )
            said = enough(f"{self.names[t]}, row {a + 1}" + (f" to {b + 1}" if b > a else "")
                          for t, a, b in _stretches(chosen))  # fmt: skip
            spots.append(Spot(said, value, "" if why else wanted, () if why else edits, why,
                              len(chosen), content=repr(chosen)))  # fmt: skip
        return spots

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
            lines = [line for line in note.splitlines() if line.strip()]
            if len(lines) == 1 and len(note) <= 200:
                edit = Edit("import note", _key(at), 0, 0, note, "")
                yield Spot(self.where(at), note, "(no note)", (edit,), content=note)
            else:
                why = "the note says more than that it was imported"
                yield Spot(self.where(at), clipped(note, 0), "", (), why, content=note)

    # -- what will be -------------------------------------------------------------------

    @property
    def fingerprint(self) -> str:
        return self.expected([])

    def _after(self, edits: Iterable[Edit]) -> dict[Cell, Json]:
        cells = dict(self.cells)
        texts: defaultdict[Cell, list[Change]] = defaultdict(list)
        for e in edits:
            if e.what == "text":
                texts[_cell(e.at)].append(Change(e.start, e.end, e.after))
            elif e.what == "import note":
                cells[_cell(e.at)] = {k: v for k, v in cells[_cell(e.at)].items() if k != "note"}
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
        return cells

    @staticmethod
    def _set(e: Edit) -> Any:
        if e.what == "text size":
            return number(e.after)
        return rgb(e.after) if e.what.endswith("color") else e.after

    def expected(self, edits: Iterable[Edit]) -> str:
        """Row heights are left out: Google fits them to the text by itself. An edit of a
        height is checked on its own, with ``holds``."""
        rows = [[*at, *_entered(cell)] for at, cell in self._after(edits).items()]
        return digest([self.rest, [r for r in rows if any(r[3:])]])

    def holds(self, edits: Iterable[Edit]) -> bool:
        for e in edits:
            if e.what == "row height":
                tab, first, last = e.at.split("|")
                for r in range(int(first), int(last) + 1):
                    if f"{self.heights.get((tab, r))} px" != e.before:
                        return False
            elif e.what == "text":
                text = self.cells.get(_cell(e.at), {}).get("userEnteredValue", {})
                if text.get("stringValue", "")[e.start : e.end] != e.before:
                    return False
            elif e.what == "import note":
                if self.cells.get(_cell(e.at), {}).get("note") != e.before:
                    return False
            elif any(self.value(e.what, self.cells.get(at, {}), self.default) != e.before
                     for at in _area(e.at)):  # fmt: skip
                return False
        return True

    def _results(self, edits: Iterable[Edit]) -> dict[Cell, Any]:
        """What each formula gives. Numbers, yes or no, and errors count as they are. In a
        text, what is replaced and what it is replaced with count as the same. So a formula
        that just shows a changed text gives the same as before, and one that compared it
        or looked it up does not."""
        same: dict[str, str] = {}
        for e in edits:
            old, new = "".join(e.before.split()), "".join(e.after.split())
            one, other = same.get(old, old), same.get(new, new)
            same |= {k: min(one, other) for k, v in same.items() if v in (one, other)}
            same |= {old: min(one, other), new: min(one, other)}
        swaps = sorted((s for s in same if s), key=len, reverse=True)
        pattern = re.compile("|".join(map(re.escape, swaps)) or r"(?!)")
        found: dict[Cell, Any] = {}
        for at, cell in self.cells.items():
            formula = cell.get("userEnteredValue", {}).get("formulaValue")
            if formula and not CHANGING.search(formula):
                result = cell.get("effectiveValue", {})
                if "stringValue" in result:
                    text = "".join(result["stringValue"].split())
                    result = pattern.sub(lambda m: same[m[0]], text)
                found[at] = result
        return found

    def results(self, edits: Iterable[Edit]) -> str:
        edits = [e for e in edits if e.what == "text"]
        return digest([[*at, r] for at, r in self._results(edits).items()]) if edits else ""

    def side_effects(self, before: Book, edits: Iterable[Edit]) -> list[str]:
        """The cells whose formula gives another result because a text was changed."""
        edits = [e for e in edits if e.what == "text"]
        if not edits:
            return []
        old = before._results(edits)
        return [self.where(at) for at, r in self._results(edits).items() if old.get(at) != r]

    def texts(self, edits: Iterable[Edit]) -> dict[str, str]:
        """The cells that get another text, and what is in them now."""
        found = {}
        for at in (_cell(e.at) for e in edits if e.what == "text"):
            title, _, cell = self.where(at).rpartition("!")
            quoted = "'" + title.replace("'", "''") + "'"
            found[f"{quoted}!{cell}"] = self.cells[at]["userEnteredValue"]["stringValue"]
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
                result.append(_cells(_cell(e.at), {}, "note"))
            elif e.what == "row height":
                tab, first, last = map(int, e.at.split("|"))
                result.append({"updateDimensionProperties": {
                    "range": {"sheetId": tab, "dimension": "ROWS", "startIndex": first,
                              "endIndex": last + 1},
                    "properties": {"pixelSize": int(number(e.after))},
                    "fields": "pixelSize"}})  # fmt: skip
            elif e.what in FIELD:
                tab, top, left, bottom, right = map(int, e.at.split("|"))
                look: Json = {}
                if e.after:
                    look = {FIELD[e.what].rpartition(".")[2]: self._set(e)}
                    if "." in FIELD[e.what]:
                        look = {"textFormat": look}
                result.append({"repeatCell": {
                    "range": {"sheetId": tab, "startRowIndex": top, "endRowIndex": bottom + 1,
                              "startColumnIndex": left, "endColumnIndex": right + 1},
                    "cell": {"userEnteredFormat": look},
                    "fields": f"userEnteredFormat.{FIELD[e.what]}"}})  # fmt: skip
        return result

    def undo(self, edits: Iterable[Edit]) -> list[Json]:
        """Requests that put the texts back as they are in this model."""
        result = []
        for at in dict.fromkeys(_cell(e.at) for e in edits if e.what == "text"):
            keys = ("userEnteredValue", "textFormatRuns")
            value = {k: self.cells[at][k] for k in keys if k in self.cells[at]}
            result.append(_cells(at, value, ",".join(keys)))
        return result


def _is_error(cell: Json) -> bool:
    return "errorValue" in cell.get("effectiveValue", {})


def _column(letters: str) -> int:
    n = 0
    for letter in letters:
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
        new["textFormatRuns"] = runs
    return new


def _entered(cell: Json) -> list[Any]:
    """What someone put into a cell. Google also returns each color in an older form."""
    runs = [{"startIndex": r.get("startIndex", 0), "format": _look(r.get("format", {}))}
            for r in cell.get("textFormatRuns", [])]  # fmt: skip
    return [
        cell.get("userEnteredValue"), cell.get("note"), runs, cell.get("dataValidation"),
        cell.get("pivotTable"), cell.get("chipRuns"), _look(cell.get("userEnteredFormat", {})),
    ]  # fmt: skip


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
