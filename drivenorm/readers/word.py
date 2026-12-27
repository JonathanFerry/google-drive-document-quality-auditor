"""Word files (.docx), read without converting them.

Every paragraph is found by walking the file itself, so text in tables, text boxes,
content controls and tracked insertions is read too. Tracked deletions are not text.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import IO, Any

import docx
from docx.document import Document
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from drivenorm.facts import FileFacts
from drivenorm.readers import LONG_HEADING, theme_fonts
from drivenorm.text import TypedBullets, scan_text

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
    "yellow": "#ffff00",
    "green": "#00ff00",
    "cyan": "#00ffff",
    "magenta": "#ff00ff",
    "blue": "#0000ff",
    "red": "#ff0000",
    "darkBlue": "#000080",
    "darkCyan": "#008080",
    "darkGreen": "#008000",
    "darkMagenta": "#800080",
    "darkRed": "#800000",
    "darkYellow": "#808000",
    "darkGray": "#808080",
    "lightGray": "#c0c0c0",
    "black": "#000000",
    "white": "#ffffff",
}
# Text boxes are stored twice: once for new versions of Word, once here for old ones.
FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"
LIST_STYLE = re.compile(r"List Bullet ([2-5])$")
NOT_BODY = ("Heading", "Title", "Subtitle")


def read(source: IO[bytes], facts: FileFacts) -> FileFacts:
    document = docx.Document(source)
    _Word(document, facts).read()
    return facts


class _Word:
    def __init__(self, document: Document, facts: FileFacts) -> None:
        self.document = document
        self.facts = facts
        self.not_read: set[str] = set()
        self.theme = theme_fonts(document.part)
        defaults = document.styles.element.find(qn("w:docDefaults"))
        self.run_defaults = self.paragraph_defaults = None
        if defaults is not None:
            self.run_defaults = defaults.find(f"{qn('w:rPrDefault')}/{qn('w:rPr')}")
            self.paragraph_defaults = defaults.find(f"{qn('w:pPrDefault')}/{qn('w:pPr')}")
        self.bullets = self._bullet_glyphs()

    def read(self) -> None:
        self._part(self.document.element.body, self.document, "paragraph {}")
        even = self.document.settings.odd_and_even_pages_header_footer
        for section in self.document.sections:
            first = section.different_first_page_header_footer
            # A file can hold headers and footers that are switched off.
            for used, label, part in (
                (True, "header", section.header),
                (True, "footer", section.footer),
                (first, "first-page header", section.first_page_header),
                (first, "first-page footer", section.first_page_footer),
                (even, "even-page header", section.even_page_header),
                (even, "even-page footer", section.even_page_footer),
            ):
                if used and not part.is_linked_to_previous:
                    self._part(part._element, part, label)
        names = [str(p.partname) for p in self.document.part.package.iter_parts()]
        for folder, what in (("charts", "charts"), ("diagrams", "SmartArt drawings")):
            if any(name.startswith(f"/word/{folder}/") for name in names):
                self.not_read.add(what)
        for rel in self.document.part.rels.values():
            label = rel.reltype.rpartition("/")[2].removesuffix("s")
            if label in ("footnote", "endnote") and not rel.is_external:
                self._part(parse_xml(rel.target_part.blob), self.document, label)

        for what in sorted(self.not_read):
            self.facts.notes.append(f"The text of {what} was not read")

    def _part(self, root: Any, parent: Any, label: str) -> None:
        if next(root.iter(MATH), None) is not None:
            self.not_read.add("equations")
        number = 0
        self.typed = TypedBullets(self.facts)
        for p in root.iter(qn("w:p")):
            if next(p.iterancestors(FALLBACK), None) is None:
                number += 1
                self._paragraph(Paragraph(p, parent), label.format(number))
        self.typed.end()

    def _runs(self, paragraph: Paragraph) -> Iterator[Run]:
        """Runs of this paragraph, also inside links and insertions, but not those of a
        text box that happens to be anchored in it."""
        for r in paragraph._p.iter(qn("w:r")):
            moved_away = next(r.iterancestors(qn("w:moveFrom")), None) is not None
            if next(r.iterancestors(qn("w:p"))) is paragraph._p and not moved_away:
                yield Run(r, paragraph)

    def _paragraph(self, paragraph: Paragraph, where: str) -> None:
        runs = list(self._runs(paragraph))
        text = "".join(run.text for run in runs)
        glyph = self._bullet(paragraph) if text.strip() else None
        self.typed.paragraph(text, where, bool(glyph))
        if not text.strip():
            return
        scan_text(self.facts, text, where)
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        body = not style.startswith(NOT_BODY)
        for run in runs:
            self._run(run, paragraph, where, body=body)
        if style.startswith("Heading") and len(text) > LONG_HEADING:
            self.facts.add(
                "long heading", f"over {LONG_HEADING} characters", where=where, snippet=text
            )
        if glyph:
            self.facts.add("bullet", glyph, where=where, snippet=text)
        spacing = self._spacing(paragraph) if body else None
        if spacing:
            self.facts.add("line spacing", spacing, where=where, snippet=text)

    def _run(self, run: Run, paragraph: Paragraph, where: str, *, body: bool) -> None:
        n = len(run.text.strip())
        if not n:
            return
        settings = list(self._settings(run, paragraph))
        add = self.facts.add
        add("font", self._font(settings), n, where=where, snippet=run.text)
        if body:
            size = _first(settings, "w:sz")
            points = int(size.get(qn("w:val"))) / 2 if size is not None else 10
            add("body text size", f"{points:g} pt", n, where=where, snippet=run.text)
        color = self._color(settings)
        if next(run._r.iterancestors(qn("w:hyperlink")), None) is not None:
            add("link color", color or "no color set", where=where, snippet=run.text)
        elif color:
            add("text color", color, n, where=where, snippet=run.text)
        elif self._themed(settings):
            self.facts.tinted()
        highlight = _first(settings, "w:highlight")
        name = highlight.get(qn("w:val")) if highlight is not None else None
        # Word has two ways to put a color behind text. Google Docs exports the second.
        shade = _first(settings, "w:shd")
        fill = shade.get(qn("w:fill"), "") if shade is not None else ""
        behind = HIGHLIGHTS.get(name or "") or (
            f"#{fill.lower()}" if re.fullmatch("[0-9A-Fa-f]{6}", fill) else None
        )
        if behind:
            add("highlight color", behind, n, where=where, snippet=run.text)

    def _settings(self, run: Run, paragraph: Paragraph) -> Iterator[Any]:
        """Run settings, most specific first: own, character style, paragraph style, defaults."""
        if run._r.rPr is not None:
            yield run._r.rPr
        for style in (run.style, paragraph.style):
            for element in _with_bases(style):
                if element.rPr is not None:
                    yield element.rPr
        if self.run_defaults is not None:
            yield self.run_defaults

    def _paragraph_settings(self, paragraph: Paragraph) -> Iterator[Any]:
        if paragraph._p.pPr is not None:
            yield paragraph._p.pPr
        for element in _with_bases(paragraph.style):
            if element.pPr is not None:
                yield element.pPr
        if self.paragraph_defaults is not None:
            yield self.paragraph_defaults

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
        color = _first(settings, "w:color")
        if color is None or color.get(qn("w:themeColor")):
            return None  # a theme color is the template's own
        value = color.get(qn("w:val"))
        return None if value in (None, "auto") else f"#{value.lower()}"

    @staticmethod
    def _themed(settings: list[Any]) -> bool:
        """A theme color that is not plain black. Word also writes down what it comes to."""
        color = _first(settings, "w:color")
        value = color.get(qn("w:val"), "auto") if color is not None else "auto"
        return value.lower() not in ("auto", "000000")

    def _spacing(self, paragraph: Paragraph) -> str | None:
        """As a multiple of a line, or an exact height in points."""
        for ppr in self._paragraph_settings(paragraph):
            spacing = ppr.find(qn("w:spacing"))
            if spacing is not None and spacing.get(qn("w:line")):
                line, rule = int(spacing.get(qn("w:line"))), spacing.get(qn("w:lineRule"), "auto")
                if rule == "auto":
                    return f"{round(line / 240, 2):g}"
                return f"{'exactly' if rule == 'exact' else 'at least'} {line / 20:g} pt"
        return "1"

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
                    if glyph == "o":  # a letter in Courier New that Word draws as a circle
                        glyph = "○"
                    key = (num.get(qn("w:numId")), level.get(qn("w:ilvl")))
                    glyphs[key] = SYMBOLS.get(glyph, glyph)
        return glyphs

    def _bullet(self, paragraph: Paragraph) -> str | None:
        for ppr in self._paragraph_settings(paragraph):
            numbering = ppr.numPr
            if numbering is not None and numbering.numId is not None:
                level = numbering.ilvl.val if numbering.ilvl is not None else 0
                glyph = self.bullets.get((str(numbering.numId.val), str(level)), "").strip()
                # Word's own style "List Bullet 2" is a second level with a list of its own.
                style = LIST_STYLE.match(paragraph.style.name or "") if paragraph.style else None
                if style and level == 0:
                    level = int(style[1]) - 1
                return f"level {level + 1}: {glyph}" if glyph else None
        return None


def _first(settings: list[Any], tag: str) -> Any:
    return next((e for s in settings if (e := s.find(qn(tag))) is not None), None)


def _with_bases(style: Any) -> Iterator[Any]:
    """A style's element and those of the styles it builds on. A damaged file can make
    the chain a circle."""
    seen: set[str] = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        yield style.element
        style = style.base_style
