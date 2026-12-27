"""Google Slides: facts from the JSON that presentations.get returns.

Text size and line spacing are left out: they differ from slide to slide on purpose.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from drivenorm.colors import from_google, unresolved
from drivenorm.facts import FileFacts
from drivenorm.text import TypedBullets, scan_text

Json = dict[str, Any]
FIELDS = "slides,layouts,masters"
DEFAULT_FONT = "Arial"


def read(deck: Json, facts: FileFacts) -> FileFacts:
    _Deck(deck, facts).read()
    return facts


def _elements(elements: list[Json]) -> Iterator[Json]:
    for element in elements:
        yield element
        yield from _elements(element.get("elementGroup", {}).get("children", []))


def _paragraphs(text: Json) -> Iterator[tuple[Json, list[Json]]]:
    """Each paragraph's marker and its runs. The API lists both in one flat row."""
    marker: Json = {}
    runs: list[Json] = []
    for element in text.get("textElements", []):
        if "paragraphMarker" in element:
            if runs:
                yield marker, runs
            marker, runs = element["paragraphMarker"], []
        elif "textRun" in element:
            runs.append(element["textRun"])
    if runs:
        yield marker, runs


class _Deck:
    def __init__(self, deck: Json, facts: FileFacts) -> None:
        self.deck, self.facts = deck, facts
        # Placeholders on layouts and masters, which slides take their look from.
        self.parents = {
            e["objectId"]: e["shape"]
            for page in deck.get("layouts", []) + deck.get("masters", [])
            for e in _elements(page.get("pageElements", []))
            if "shape" in e and "objectId" in e
        }

        self.schemes = {
            master.get("objectId"): {
                pair.get("type", ""): value
                for pair in master.get("pageProperties", {}).get("colorScheme", {}).get(
                    "colors", [])
                if (value := from_google({"rgbColor": pair.get("color", {})}))
            }
            for master in deck.get("masters", [])
        }  # fmt: skip
        self.scheme: dict[str, str] = {}

    def read(self) -> None:
        for number, slide in enumerate(self.deck.get("slides", []), 1):
            where = f"slide {number}"
            self.facts.here = f"#slide=id.{slide['objectId']}" if "objectId" in slide else ""
            master = slide.get("slideProperties", {}).get("masterObjectId")
            self.scheme = self.schemes.get(master, {})
            for element in _elements(slide.get("pageElements", [])):
                if "shape" in element:
                    self._text(element["shape"].get("text", {}), element["shape"], where)
                for row in element.get("table", {}).get("tableRows", []):
                    for cell in row.get("tableCells", []):
                        self._text(cell.get("text", {}), {}, f"{where}, table")
                art = element.get("wordArt", {}).get("renderedText", "")
                scan_text(self.facts, art, f"{where}, word art")
            self._notes(slide.get("slideProperties", {}).get("notesPage", {}), where)

    def _notes(self, page: Json, where: str) -> None:
        """Only the characters: the look of speaker notes is nobody's choice."""
        wanted = page.get("notesProperties", {}).get("speakerNotesObjectId")
        for element in page.get("pageElements", []):
            if wanted and element.get("objectId") == wanted:
                for _, runs in _paragraphs(element.get("shape", {}).get("text", {})):
                    text = "".join(r.get("content", "") for r in runs)
                    scan_text(self.facts, text, f"{where}, speaker notes")

    def _text(self, text: Json, shape: Json, where: str) -> None:
        typed = TypedBullets(self.facts)
        for marker, runs in _paragraphs(text):
            content = "".join(r.get("content", "") for r in runs).strip("\n")
            bullet = marker.get("bullet")
            typed.paragraph(content, where, bool(bullet))
            if not content.strip():
                continue
            scan_text(self.facts, content, where)
            level = bullet.get("nestingLevel", 0) if bullet else 0
            inherited = list(self._inherited(shape, level))
            for run in runs:
                self._run(run, inherited, where)
            glyph = (bullet or {}).get("glyph", "")
            # "1." and "a." are numbering. A letter alone is a Word bullet in the wrong font.
            if glyph and (len(glyph) == 1 or not any(c.isalnum() for c in glyph)):
                value = f"level {level + 1}: {glyph}"
                self.facts.add("bullet", value, where=where, snippet=content)
            tint = from_google((bullet or {}).get("bulletStyle", {}).get("foregroundColor"))
            if tint:
                self.facts.add("bullet color", tint, where=where, snippet=content)
        typed.end()

    def _inherited(self, shape: Json, level: int) -> Iterator[Json]:
        """Text styles of the parent placeholders, nearest first. Google keeps each
        level's style on the line break that ends the parent's paragraph."""
        seen: set[str] = set()
        while (parent := shape.get("placeholder", {}).get("parentObjectId")) not in seen | {None}:
            seen.add(parent)
            shape = self.parents.get(parent, {})
            for marker, runs in _paragraphs(shape.get("text", {})):
                if marker.get("bullet", {}).get("nestingLevel", 0) == level:
                    yield runs[-1].get("style", {})
                    break

    def _run(self, run: Json, inherited: list[Json], where: str) -> None:
        text = run.get("content", "")
        n = len(text.strip())
        if not n:
            return
        own = run.get("style", {})
        add = self.facts.add

        def style(key: str) -> Any:
            return next((s[key] for s in (own, *inherited) if key in s), None)

        add("font", style("fontFamily") or DEFAULT_FONT, n, where=where, snippet=text)
        color = from_google(style("foregroundColor"))
        if "link" in own:
            add("link color", color or "no color set", where=where, snippet=text)
            if not style("underline"):
                add("link without underline", "no underline", where=where, snippet=text)
        elif color:
            add("text color", color, n, where=where, snippet=text)
        elif why := unresolved(style("foregroundColor"), self.scheme, "text"):
            add("unresolved color", why, where=where, snippet=text)
        highlight = from_google(own.get("backgroundColor"))
        if highlight:
            add("highlight color", highlight, n, where=where, snippet=text)
