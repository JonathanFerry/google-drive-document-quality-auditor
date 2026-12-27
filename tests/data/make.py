"""Makes the Office fixtures: written by python-docx and friends, then opened and saved
again by LibreOffice, so that they come from a program this tool shares no code with.

    python -m tests.data.make        needs LibreOffice's soffice on the PATH

The text is made up. The tests only read the results, so they do not need LibreOffice.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import docx
import openpyxl
import pptx
from docx.shared import Pt, RGBColor
from openpyxl.styles import Font, PatternFill

HERE = Path(__file__).parent


def word(path: Path) -> None:
    d = docx.Document()
    d.styles["Normal"].font.name = "Georgia"
    d.styles["Normal"].font.size = Pt(12)
    d.styles["Normal"].paragraph_format.line_spacing = 1.5
    d.add_heading("Field report", 1)
    p = d.add_paragraph("The gate was closed\u2014use the bridge. ")
    run = p.add_run("Ask the \u201cranger\u201d first.")
    run.font.name, run.font.size, run.font.color.rgb = "Verdana", Pt(9), RGBColor(0xC0, 0, 0)
    d.add_paragraph("Bring a map", style="List Bullet")
    d.add_paragraph("A paper one", style="List Bullet 2")
    table = d.add_table(1, 1)
    table.cell(0, 0).text = "[TBD]"
    d.sections[0].footer.paragraphs[0].text = 'Page "one"'
    d.save(path)


def excel(path: Path) -> None:
    b = openpyxl.Workbook()
    tab = b.active
    tab.title = "Stock"
    rows = [("Item", "Left", "Due"), ("Rope \u2013 long", -5, "2026-01-31"), ("Tent", 2, "=1/0")]
    for row in rows:
        tab.append(row)
    for row in tab.iter_rows():
        for cell in row:
            cell.font = Font(name="Georgia", size=12)
    tab["A3"].font = Font(name="Verdana", size=9, color="FFC00000")
    tab["B2"].fill = PatternFill("solid", fgColor="FFFFFF00")
    b.save(path)


def powerpoint(path: Path) -> None:
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "The \u201cplan\u201d"
    frame = slide.placeholders[1].text_frame
    frame.text = "Walk\u2014then rest"
    frame.paragraphs[0].runs[0].font.name = "Verdana"
    deeper = frame.add_paragraph()
    deeper.text, deeper.level = "Drink", 1
    deck.core_properties.last_modified_by = ""
    deck.save(path)


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        for name, make in (("doc.docx", word), ("sheet.xlsx", excel), ("deck.pptx", powerpoint)):
            source = Path(folder) / name
            make(source)
            command = ["soffice", "--headless", "--convert-to", source.suffix[1:]]
            subprocess.run([*command, "--outdir", str(HERE), str(source)], check=True)


if __name__ == "__main__":
    main()
