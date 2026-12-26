"""Word files (.docx), read without converting them."""

from __future__ import annotations

from collections.abc import Iterator
from typing import IO, Any

import docx
from docx.document import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from drivenorm.facts import FileFacts
from drivenorm.readers import LONG_HEADING
from drivenorm.text import scan_text

# Word stores many bullets as codes in the Symbol and Wingdings fonts.
SYMBOLS = {
    "\uf0b7": "●",
    "\u00b7": "●",
    "\uf0a7": "▪",
    "\uf0fc": "✓",
    "\uf0d8": "➢",
    "\uf071": "❑",
    "\uf0a8": "◻",
    "\uf076": "❖",
}


# The fixed colors behind Word's highlighter names.
HIGHLIGHTS = {
    "YELLOW": "#ffff00",
    "BRIGHT_GREEN": "#00ff00",
    "TURQUOISE": "#00ffff",
    "PINK": "#ff00ff",
    "BLUE": "#0000ff",
    "RED": "#ff0000",
    "DARK_BLUE": "#000080",
    "TEAL": "#008080",
    "GREEN": "#008000",
    "VIOLET": "#800080",
    "DARK_RED": "#800000",
    "DARK_YELLOW": "#808000",
    "GRAY_50": "#808080",
    "GRAY_25": "#c0c0c0",
    "BLACK": "#000000",
    "WHITE": "#ffffff",
}


def read(source: IO[bytes], facts: FileFacts) -> FileFacts:
    document = docx.Document(source)
    _Word(document, facts).read()
    return facts


class _Word:
    def __init__(self, document: Document, facts: FileFacts) -> None:
        self.document = document
        self.facts = facts
        self.theme = self._theme_fonts()
        defaults = document.styles.element.find(f"{qn('w:docDefaults')}/{qn('w:rPrDefault')}")
        self.defaults = defaults.find(qn("w:rPr")) if defaults is not None else None
        self.bullets = self._bullet_glyphs()

    def read(self) -> None:
        for number, paragraph in enumerate(self._paragraphs(self.document), 1):
            self._paragraph(paragraph, f"paragraph {number}")
        for section in self.document.sections:
            for label, part in (("header", section.header), ("footer", section.footer)):
                if not part.is_linked_to_previous:
                    for paragraph in self._paragraphs(part):
                        self._paragraph(paragraph, label)

    def _paragraphs(self, container: Any) -> Iterator[Paragraph]:
        for item in container.iter_inner_content():
            if isinstance(item, Table):
                seen = set()
                for row in item.rows:
                    for cell in row.cells:
                        if cell._tc not in seen:  # a merged cell is listed more than once
                            seen.add(cell._tc)
                            yield from self._paragraphs(cell)
            else:
                yield item

    def _paragraph(self, paragraph: Paragraph, where: str) -> None:
        text = paragraph.text
        if not text.strip():
            return
        scan_text(self.facts, text, where)
        style = paragraph.style.name if paragraph.style is not None else ""
        heading = (style or "").startswith("Heading")
        for link in paragraph.hyperlinks:
            for run in link.runs:
                self._run(run, paragraph, where, body=not heading, link=True)
        for run in paragraph.runs:
            self._run(run, paragraph, where, body=not heading, link=False)
        if heading and len(text) > LONG_HEADING:
            self.facts.add(
                "long heading", f"over {LONG_HEADING} characters", where=where, snippet=text
            )
        glyph = self._bullet(paragraph)
        if glyph:
            self.facts.add("bullet", glyph, where=where, snippet=text)

    def _run(self, run: Run, paragraph: Paragraph, where: str, *, body: bool, link: bool) -> None:
        n = len(run.text.strip())
        if not n:
            return
        settings = list(self._settings(run, paragraph))
        add = self.facts.add
        add("font", self._font(settings), n, where=where, snippet=run.text)
        size = next((s.find(qn("w:sz")) for s in settings if s.find(qn("w:sz")) is not None), None)
        if body:
            points = int(size.get(qn("w:val"))) / 2 if size is not None else 10
            add("body text size", f"{points:g} pt", n, where=where, snippet=run.text)
        color = self._color(settings)
        if link:
            add("link color", color or "no color set", where=where, snippet=run.text)
        elif color:
            add("text color", color, n, where=where, snippet=run.text)
        highlight = run.font.highlight_color
        if highlight is not None:
            color = HIGHLIGHTS.get(highlight.name, highlight.name.lower())
            add("highlight color", color, n, where=where, snippet=run.text)

    def _settings(self, run: Run, paragraph: Paragraph) -> Iterator[Any]:
        """Run settings, most specific first: own, character style, paragraph style, defaults."""
        if run._r.rPr is not None:
            yield run._r.rPr
        for style in (run.style, paragraph.style):
            while style is not None:
                if style.element.rPr is not None:
                    yield style.element.rPr
                style = style.base_style
        if self.defaults is not None:
            yield self.defaults

    def _font(self, settings: list[Any]) -> str:
        for rpr in settings:
            fonts = rpr.find(qn("w:rFonts"))
            if fonts is None:
                continue
            theme = fonts.get(qn("w:asciiTheme"))
            if theme:
                return self.theme.get(theme[:5], "Calibri")
            if fonts.get(qn("w:ascii")):
                return str(fonts.get(qn("w:ascii")))
        return "Times New Roman"  # what Word uses when nothing is set

    @staticmethod
    def _color(settings: list[Any]) -> str | None:
        for rpr in settings:
            color = rpr.find(qn("w:color"))
            if color is not None:
                value = color.get(qn("w:val"))
                return None if value in (None, "auto") else f"#{value.lower()}"
        return None

    def _theme_fonts(self) -> dict[str, str]:
        """{"major": heading font, "minor": body font} from the theme."""
        from lxml import etree

        for rel in self.document.part.rels.values():
            if rel.reltype.endswith("/theme"):
                parser = etree.XMLParser(resolve_entities=False, no_network=True)
                root = etree.fromstring(rel.target_part.blob, parser)
                ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
                return {
                    k: found[0].get("typeface")
                    for k in ("major", "minor")
                    if (found := root.findall(f".//a:{k}Font/a:latin", ns))
                }
        return {}

    def _bullet_glyphs(self) -> dict[tuple[str, str], str]:
        """(numbering id, level) to glyph, for lists that are bullets."""
        try:
            numbering = self.document.part.numbering_part.element
        except (KeyError, NotImplementedError):
            return {}
        abstract = {a.get(qn("w:abstractNumId")): a for a in numbering.findall(qn("w:abstractNum"))}
        glyphs = {}
        for num in numbering.findall(qn("w:num")):
            link = num.find(qn("w:abstractNumId"))
            source = abstract.get(link.get(qn("w:val"))) if link is not None else None
            for level in source.findall(qn("w:lvl")) if source is not None else []:
                fmt, text = level.find(qn("w:numFmt")), level.find(qn("w:lvlText"))
                if fmt is not None and fmt.get(qn("w:val")) == "bullet" and text is not None:
                    glyph = text.get(qn("w:val")) or ""
                    key = (num.get(qn("w:numId")), level.get(qn("w:ilvl")))
                    glyphs[key] = SYMBOLS.get(glyph, glyph)
        return glyphs

    def _bullet(self, paragraph: Paragraph) -> str | None:
        sources = [paragraph._p.pPr]
        style = paragraph.style
        while style is not None:
            sources.append(style.element.pPr)
            style = style.base_style
        for ppr in sources:
            numbering = ppr.numPr if ppr is not None else None
            if numbering is not None and numbering.numId is not None:
                level = numbering.ilvl.val if numbering.ilvl is not None else 0
                glyph = self.bullets.get((str(numbering.numId.val), str(level)))
                return f"level {level + 1}: {glyph}" if glyph else None
        return None
