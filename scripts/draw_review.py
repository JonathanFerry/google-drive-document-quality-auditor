"""Draw the review Sheet, as made for a few made-up files, for the documents.

    python scripts/draw_review.py    # writes docs/images/review-sheet.svg

The real program fills in the Sheet, in the simulated Google of the tests. Nothing here comes
from a real Drive. It is a drawing of what the Sheet holds, not a photo of Google's page.
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
import tempfile
from html import escape
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from drivenorm import cli  # noqa: E402
from drivenorm.drive import GOOGLE_SHEET  # noqa: E402
from drivenorm.normalize.review import FILES, FINDINGS, WIDTHS  # noqa: E402
from tests.workspace import (  # noqa: E402
    Cell,
    Para,
    SimBook,
    SimDoc,
    Workspace,
    look,
    sign_in,
)

OUT = ROOT / "docs" / "images" / "review-sheet.svg"
RULES = """
[[rule]]
feature = "dash"
forbidden = ["em dash"]
use = "hyphen"

[[rule]]
feature = "placeholder"
allowed = []

[[rule]]
feature = "error cell"
allowed = []
"""
BODY, OTHER = look("Georgia", 12), look("Comic Sans MS", 12)
SIZE, LINE, PAD = 13, 18, 7
FILL = {"Approve": "#b7e1cd", "Reject": "#f4c7c3"}


def made_up_drive() -> Workspace:
    google = Workspace()
    notes, trips = google.folder("Notes"), google.folder("Trips")
    for n in range(1, 15):
        google.add(f"made-up-document-{n:03}", f"Field Notes #{n}",
                   SimDoc(Para.of((f"Day {n} - the river was high.", BODY))), notes)  # fmt: skip
    google.add("made-up-document-101", "Trip Report #7", SimDoc(
        Para.of(("The trail is closed — take the bridge — or wait.", BODY)),
        Para.of(("Bring ", BODY), ("warm socks", OTHER), (" and a map.", BODY)),
        Para.of(("Guide: [TBD]", BODY)),
    ), trips)  # fmt: skip
    google.add("made-up-spreadsheet-1", "Packing List", SimBook({"List": {
        (0, 0): Cell("Item"), (0, 1): Cell("Note"),
        (1, 0): Cell("Boots"), (1, 1): Cell("size 44 — wide"),
        (2, 0): Cell("Weight"), (2, 1): Cell("#REF!"),
    }}), trips, GOOGLE_SHEET)  # fmt: skip
    return google


def run(*args: str) -> str:
    said = io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        cli.main(list(args))
    return said.getvalue()


def sheet() -> dict[str, list[list[str]]]:
    """A review that is under way: one change made, others decided or not."""
    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        google = made_up_drive()
        sign_in(patch, Path(folder), google)
        (Path(folder) / "rules.toml").write_text(RULES, "utf-8")
        run("learn")
        run("review", "--all", "--rules-only")
        run("review", "--give-up")
        run("review", "--all")
        google.decide("Approve", Where="paragraph 1, place 1 of 2")
        google.decide("Reject", Where="paragraph 1, place 2 of 2")
        code = re.search(r"--confirm (\w+)", run("preview"))
        assert code
        run("apply", "--confirm", code[1])
        google.decide("Approve", Check="font")
        return {t: google.grids[google.sheet][t] for t in (FINDINGS, FILES)}


def wrapped(text: str, width: int) -> list[str]:
    """Lines that fit. The width of a letter is estimated, a little too wide."""
    most, lines = int((width - 2 * PAD) / (SIZE * 0.53)), []
    for paragraph in str(text).split("\n"):
        line = ""
        for word in paragraph.split(" "):
            if line and len(line) + 1 + len(word) > most:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}" if line else word
        lines.append(line)
    return lines


def table(title: str, rows: list[list[str]], top: int) -> tuple[list[str], int]:
    widths = WIDTHS[title]
    out = [f'<text x="0" y="{top}" class="tab">{title}</text>']
    y = top + 10
    for n, row in enumerate(rows):
        cells = [wrapped(v, w) for v, w in zip(row, widths, strict=False)]
        height, x = max(map(len, cells)) * LINE + PAD, 0
        for column, (lines, width) in enumerate(zip(cells, widths, strict=True)):
            choice = "ecision" in rows[0][column] and n > 0
            fill = "#f3f3f3" if not n else FILL.get(row[column], "#fff") if choice else "#fff"
            out.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="{fill}"/>')
            linked = column == 0 or rows[0][column] == "Location"
            for m, line in enumerate(lines):
                state = rows[0][column] == "Proposed fix" and not m and line[:1] == "["
                style = "head" if not n else "link" if linked else "status" if state else ""
                at = f'x="{x + PAD}" y="{y + (m + 1) * LINE - 3}"'
                out.append(f'<text {at} class="{style}">{escape(line)}</text>')
            if choice:
                out.append(f'<text x="{x + width - 18}" y="{y + LINE - 3}">▾</text>')
            x += width
        y += height
    return out, y


def draw() -> str:
    held = sheet()
    first, below = table(FINDINGS, held[FINDINGS], 18)
    second, end = table(FILES, held[FILES], below + 34)
    width = sum(WIDTHS[FINDINGS])
    style = (
        f"text{{font:{SIZE}px Arial,Helvetica,sans-serif;fill:#202124}}"
        "rect{stroke:#dadce0}.head,.tab{font-weight:bold}.link{fill:#1155cc;"
        "text-decoration:underline}.status{fill:#5f6368;font-style:italic}"
    )
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1 0 {width + 2} {end + 2}" role="img">',
        "<title>The review Sheet for a few made-up files</title>",
        f"<style>{style}</style>", f'<rect x="-1" width="{width + 2}" height="{end + 2}" '
        'fill="#fff" style="stroke:none"/>', *first, *second, "</svg>", ""])  # fmt: skip


if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(draw(), "utf-8")
    print(OUT.relative_to(ROOT))
