"""The checks that Google Sheets and Excel files share."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from drivenorm.facts import FileFacts
from drivenorm.text import scan_text

YES = frozenset({"x", "y", "yes", "true", "+", "✓", "✔", "☑"})
NO = frozenset({"n", "no", "false", "-", "\u2013", "\u2212", "✗", "✘", "☐"})
YES_NO = YES | NO | {"+/-"}
EMPTY_SIGNS = frozenset({"-", "\u2013", "\u2212"})  # alone, these often mean "nothing here"
IMPORT_NOTE = "imported from microsoft excel"
MIN_YES_NO = 3
ERROR_CODE = re.compile(r"#(REF!|DIV/0!|VALUE!|N/A|NAME\?|NUM!|NULL!|ERROR!)")
SAYS_ERROR = re.compile(r"\s*#?error[!.]?\s*", re.I)


def typed_error(text: str) -> str:
    """An error that is text and not the result of a formula, as an import leaves it."""
    code = ERROR_CODE.search(text)
    return f"typed {code[0]}" if code else "typed ERROR" if SAYS_ERROR.fullmatch(text) else ""


def answers(cells: Sequence[tuple[int, str]]) -> list[tuple[int, str]]:
    """The cells of a column that only says X, yes, no and so on, apart from its heading."""
    if cells and cells[0][1].lower() not in YES_NO:
        cells = cells[1:]
    said = {text.lower() for _, text in cells}
    fits = len(cells) >= MIN_YES_NO and said <= YES_NO and not said <= EMPTY_SIGNS
    return list(cells) if fits else []


def said(cells: Sequence[tuple[int, str]]) -> str:
    """ "NO/YES" for a column of these answers"""
    return "/".join(sorted({text.upper() for _, text in cells}))


# How wide a letter is, as a part of the text size. Google measures with the real font, which
# a program here can't, so these are rough and rather too wide.
_THIN, _WIDE = set("iljtfrI.,:;'|!()[]{} /-"), set("mwMWGOQ@%&—")
PADDING = 10


def text_width(text: str, points: float, bold: bool) -> int:
    ems = sum(
        0.33 if c in _THIN else 0.9 if c in _WIDE or ord(c) > 0x2E7F
        else 0.7 if c.isupper() else 0.55
        for c in text
    )  # fmt: skip
    return math.ceil(ems * points * 4 / 3 * (1.08 if bold else 1) + PADDING)


def narrow_columns(
    rows: Sequence[Mapping[int, Any]],
    widths: Mapping[int, int],
    merged: Collection[tuple[int, int]],
) -> list[tuple[int, int, str, int, int]]:
    """(row, column, heading, width, width it needs) of each column that cuts its heading.
    ``rows`` holds Google's cells. Headings are the first row with two texts or more, with
    something below it."""
    filled: dict[int, Any] = {}
    r = -1
    while len(filled) < 2:
        r += 1
        if r == len(rows):
            return []
        filled = {c: v for c, v in rows[r].items() if v.get("formattedValue", "").strip()}
    values = [cell.get("effectiveValue", {}) for cell in filled.values()]
    if any(not {"numberValue", "errorValue", "boolValue"}.isdisjoint(v) for v in values):
        return []
    if not any(cell.get("formattedValue", "").strip() for row in rows[r + 1 :]
               for cell in row.values()):  # fmt: skip
        return []
    found = []
    for c, cell in sorted(filled.items()):
        look = cell.get("effectiveFormat", {})
        if (r, c) in merged or c not in widths or look.get("textRotation"):
            continue
        text, style = cell["formattedValue"], look.get("textFormat", {})
        pieces = text.split() if look.get("wrapStrategy") == "WRAP" else text.splitlines()
        needs = max(
            text_width(p, style.get("fontSize", 10), style.get("bold", False)) for p in pieces
        )
        room, side = widths[c], c + 1
        if look.get("wrapStrategy", "OVERFLOW_CELL") == "OVERFLOW_CELL":
            while side in widths and not rows[r].get(side, {}).get("formattedValue", "").strip():
                room, side = room + widths[side], side + 1  # the text runs on over empty cells
        if needs * 0.85 > room:  # the estimate can be that much too wide
            found.append((r, c, text, widths[c], needs))
    return found


def column_letter(index: int) -> str:
    """0 is A, 25 is Z, 26 is AA."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


class CellScan:
    """Collects one tab's cells, then draws the conclusions that need all of them."""

    def __init__(self, facts: FileFacts, tab: str) -> None:
        self.facts = facts
        self.tab = tab
        self.link = facts.here  # opens the tab, if it is one of Google
        self.columns: defaultdict[int, list[tuple[int, str]]] = defaultdict(list)
        self.last_row = -1
        self.last_column = -1

    def where(self, row: int, column: int) -> str:
        return f"{self.tab}!{column_letter(column)}{row + 1}"

    def at(self, row: int, column: int) -> str:
        """The same, and what is added next is in this cell."""
        cell = f"&range={column_letter(column)}{row + 1}"
        self.facts.here = self.link + cell if self.link else ""
        return self.where(row, column)

    def cell(
        self,
        row: int,
        column: int,
        text: str,
        *,
        font: str,
        size: float | None = None,
        color: str | None = None,
        fill: str | None = None,
        note: str = "",
        error: bool = False,
        checkbox: bool = False,
        number: bool = False,
        link: bool = False,
        used: bool = False,
    ) -> None:
        """``used``: there is something in it even if it shows nothing."""
        add, where = self.facts.add, self.at(row, column)
        if note and IMPORT_NOTE in note.lower():
            add("import note", "note from the Excel import", where=where, snippet=note)
        if fill and fill != "#ffffff":
            add("cell color", fill, where=where, snippet=text)
        if not text.strip():
            if checkbox or used or note:
                self._used(row, column)
            add("font of empty cells", font, where=where)
            return
        self._used(row, column)
        add("font", font, where=where, snippet=text)
        if size:
            add("text size", f"{size:g} pt", where=where, snippet=text)
        if color:
            add("link color" if link else "text color", color, where=where, snippet=text)
        if error or checkbox or number:
            self.facts.saw(where, text)
        if error:
            add("error cell", text.strip(), where=where, snippet=text)
        elif not checkbox:
            if typed := typed_error(text):
                add("error cell", typed, where=where, snippet=text)
            if not number:  # the "-" in -5 or 2026-01-31 is no habit of writing
                scan_text(self.facts, text, where)
            self.columns[column].append((row, text.strip()))

    def _used(self, row: int, column: int) -> None:
        self.last_row = max(self.last_row, row)
        self.last_column = max(self.last_column, column)

    def finish(self, grid_rows: int | None = None, grid_columns: int | None = None) -> None:
        for column, cells in sorted(self.columns.items()):
            self._yes_no(column, cells)
        if grid_rows is None or grid_columns is None or self.last_row < 0:
            return
        self.facts.here = self.link
        spare = (grid_rows - self.last_row - 1, grid_columns - self.last_column - 1)
        for n, what in zip(spare, ("empty rows", "empty columns"), strict=True):
            self.facts.add(
                "unused grid", what, n, where=self.tab, snippet=f"{n:,} {what} after the data"
            )

    def _yes_no(self, column: int, cells: list[tuple[int, str]]) -> None:
        found = answers(cells)
        if found:
            where = self.at(found[0][0], column)
            self.facts.add("yes/no text", said(found), len(found), where=where,
                           snippet=found[0][1])  # fmt: skip
