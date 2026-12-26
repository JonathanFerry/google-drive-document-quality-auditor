"""PowerPoint files (.pptx), read without converting them."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import IO, Any

import pptx
from lxml import etree
from pptx.oxml.ns import qn

from drivenorm.facts import FileFacts
from drivenorm.text import scan_text

# PowerPoint stores many bullets as letters in the Wingdings font.
WINGDINGS = {"§": "▪", "Ø": "➢", "ü": "✓", "q": "❑", "v": "❖", "l": "●", "n": "■"}
TITLES = {"title", "ctrTitle"}


def read(source: IO[bytes], facts: FileFacts) -> FileFacts:
    _Deck(pptx.Presentation(source), facts).read()
    return facts


class _Deck:
    def __init__(self, deck: Any, facts: FileFacts) -> None:
        self.deck, self.facts = deck, facts
        self.defaults = deck.part._element.find(qn("p:defaultTextStyle"))
        self.themes: dict[str, dict[str, str]] = {}  # by master

    def read(self) -> None:
        for number, slide in enumerate(self.deck.slides, 1):
            where = f"slide {number}"
            master = slide.slide_layout.slide_master
            fonts = self._theme_fonts(master)
            for shape in self._shapes(slide.shapes):
                if shape.has_text_frame:
                    styles = list(self._list_styles(shape, master))
                    self._text(shape.text_frame, styles, fonts, where)
                elif getattr(shape, "has_table", False):
                    for cell in shape.table.iter_cells():
                        if not cell.is_spanned:
                            self._text(cell.text_frame, [self.defaults], fonts, f"{where}, table")
            notes = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
            for paragraph in notes.paragraphs if notes is not None else []:
                scan_text(self.facts, paragraph.text, f"{where}, speaker notes")

    def _shapes(self, shapes: Iterable[Any]) -> Iterator[Any]:
        for shape in shapes:
            if hasattr(shape, "shapes"):  # a group
                yield from self._shapes(shape.shapes)
            else:
                yield shape

    def _list_styles(self, shape: Any, master: Any) -> Iterator[Any]:
        """Where a shape's look comes from, nearest first."""
        at = shape
        while at is not None:
            body = at._element.find(qn("p:txBody"))
            yield body.find(qn("a:lstStyle")) if body is not None else None
            at = getattr(at, "_base_placeholder", None)
        if shape.is_placeholder:
            kind = shape._element.ph.get("type", "obj")
            name = "p:titleStyle" if kind in TITLES else "p:bodyStyle"
            yield master._element.find(f"{qn('p:txStyles')}/{qn(name)}")
        yield self.defaults

    def _text(self, frame: Any, styles: list[Any], fonts: dict[str, str], where: str) -> None:
        for paragraph in frame.paragraphs:
            text = paragraph.text
            if not text.strip():
                continue
            scan_text(self.facts, text, where)
            level = paragraph.level
            tag = qn(f"a:lvl{level + 1}pPr")
            found = (s.find(tag) for s in styles if s is not None)
            levels = [s for s in found if s is not None]
            inherited = [s.find(qn("a:defRPr")) for s in levels]
            for run in paragraph.runs:
                self._run(run, inherited, fonts, where)
            glyph = self._bullet([paragraph._p.pPr, *levels])
            if glyph:
                value = f"level {level + 1}: {glyph}"
                self.facts.add("bullet", value, where=where, snippet=text)

    def _run(self, run: Any, inherited: list[Any], fonts: dict[str, str], where: str) -> None:
        n = len(run.text.strip())
        if not n:
            return
        own = run._r.rPr
        settings = [s for s in (own, *inherited) if s is not None]
        add = self.facts.add
        latin = next((f for s in settings if (f := s.find(qn("a:latin"))) is not None), None)
        font = latin.get("typeface") if latin is not None else "+mn-lt"
        add("font", fonts.get(font, font), n, where=where, snippet=run.text)
        color = self._color(settings)
        if own is not None and own.find(qn("a:hlinkClick")) is not None:
            add("link color", color or "no color set", where=where, snippet=run.text)
        elif color:
            add("text color", color, n, where=where, snippet=run.text)
        marked = own.find(f"{qn('a:highlight')}/{qn('a:srgbClr')}") if own is not None else None
        if marked is not None:
            value = f"#{marked.get('val').lower()}"
            add("highlight color", value, n, where=where, snippet=run.text)

    @staticmethod
    def _color(settings: list[Any]) -> str | None:
        for s in settings:
            fill = s.find(qn("a:solidFill"))
            if fill is not None:
                exact = fill.find(qn("a:srgbClr"))  # anything else is a theme color
                return f"#{exact.get('val').lower()}" if exact is not None else None
        return None

    @staticmethod
    def _bullet(settings: list[Any]) -> str | None:
        for s in settings:
            if s is None:
                continue
            if s.find(qn("a:buNone")) is not None or s.find(qn("a:buAutoNum")) is not None:
                return None
            char = s.find(qn("a:buChar"))
            if char is not None:
                font = s.find(qn("a:buFont"))
                glyph = str(char.get("char"))
                wingdings = font is not None and font.get("typeface") == "Wingdings"
                return WINGDINGS.get(glyph, glyph) if wingdings else glyph
        return None

    def _theme_fonts(self, master: Any) -> dict[str, str]:
        """What "+mj-lt" (headings) and "+mn-lt" (body) stand for in this theme."""
        key = str(master.part.partname)
        if key not in self.themes:
            fonts = {"+mj-lt": "Calibri", "+mn-lt": "Calibri"}
            for rel in master.part.rels.values():
                if rel.reltype.endswith("/theme"):
                    parser = etree.XMLParser(resolve_entities=False, no_network=True)
                    root = etree.fromstring(rel.target_part.blob, parser)
                    for code, part in (("+mj-lt", "majorFont"), ("+mn-lt", "minorFont")):
                        latin = root.find(f".//{qn(f'a:{part}')}/{qn('a:latin')}")
                        if latin is not None and latin.get("typeface"):
                            fonts[code] = latin.get("typeface")
            self.themes[key] = fonts
        return self.themes[key]
