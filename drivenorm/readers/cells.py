"""The checks that Google Sheets and Excel files share."""

from __future__ import annotations

from collections import defaultdict

from drivenorm.facts import FileFacts
from drivenorm.text import scan_text

YES_NO = {"x", "y", "n", "yes", "no", "true", "false"}
IMPORT_NOTE = "imported from microsoft excel"
MIN_YES_NO = 3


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
        self.columns: defaultdict[int, list[tuple[int, str]]] = defaultdict(list)
        self.last_row = -1
        self.last_column = -1

    def where(self, row: int, column: int) -> str:
        return f"{self.tab}!{column_letter(column)}{row + 1}"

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
    ) -> None:
        add, where = self.facts.add, self.where(row, column)
        if note and IMPORT_NOTE in note.lower():
            add("import note", "note from the Excel import", where=where, snippet=note)
        if fill and fill != "#ffffff":
            add("cell color", fill, where=where, snippet=text)
        if not text.strip():
            if checkbox:
                self._used(row, column)
            add("font of empty cells", font, where=where)
            return
        self._used(row, column)
        add("font", font, where=where, snippet=text)
        if size:
            add("text size", f"{size:g} pt", where=where, snippet=text)
        if color:
            add("text color", color, where=where, snippet=text)
        if error or checkbox or number:
            self.facts.saw(where, text)
        if error:
            add("error cell", text.strip(), where=where, snippet=text)
        elif not checkbox:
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
        spare = (grid_rows - self.last_row - 1, grid_columns - self.last_column - 1)
        for n, what in zip(spare, ("empty rows", "empty columns"), strict=True):
            self.facts.add(
                "unused grid", what, n, where=self.tab, snippet=f"{n:,} {what} after the data"
            )

    def _yes_no(self, column: int, cells: list[tuple[int, str]]) -> None:
        """A column that only says X, yes, no and so on, apart from its heading."""
        if cells and cells[0][1].lower() not in YES_NO:
            cells = cells[1:]
        answers = [(row, text) for row, text in cells if text.lower() in YES_NO]
        if len(answers) >= MIN_YES_NO and len(answers) == len(cells):
            seen = "/".join(sorted({text.upper() for _, text in answers}))
            self.facts.add(
                "yes/no text",
                seen,
                len(answers),
                where=self.where(answers[0][0], column),
                snippet=answers[0][1],
            )
