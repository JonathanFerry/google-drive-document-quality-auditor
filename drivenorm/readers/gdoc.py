"""Google Docs: facts from the JSON that documents.get returns."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from drivenorm.colors import from_google
from drivenorm.facts import FileFacts
from drivenorm.readers import LONG_HEADING
from drivenorm.text import scan_text

Json = dict[str, Any]
DEFAULT_FONT = "Arial"
DEFAULT_SIZE = 11


def read(doc: Json, facts: FileFacts) -> FileFacts:
    tabs = list(_tabs(doc.get("tabs", [])))
    for tab in tabs:
        title = tab.get("tabProperties", {}).get("title", "")
        label = title if len(tabs) == 1 else "one of several"
        facts.add("tab name", label, where="tab name", snippet=title)
        _DocTab(facts, tab.get("documentTab", {}), title if len(tabs) > 1 else "").read()
    if not tabs:  # an answer without tabs content has the body at the top
        _DocTab(facts, doc, "").read()
    return facts


def _tabs(tabs: list[Json]) -> Iterator[Json]:
    for tab in tabs:
        yield tab
        yield from _tabs(tab.get("childTabs", []))


class _DocTab:
    def __init__(self, facts: FileFacts, tab: Json, title: str) -> None:
        self.facts = facts
        self.tab = tab
        self.prefix = f"tab '{title}', " if title else ""
        self.named = {
            s["namedStyleType"]: s
            for s in tab.get("namedStyles", {}).get("styles", [])
            if "namedStyleType" in s
        }

    def read(self) -> None:
        self._content(self.tab.get("body", {}).get("content", []), "paragraph")
        for part in ("headers", "footers", "footnotes"):
            for section in self.tab.get(part, {}).values():
                self._content(section.get("content", []), part[:-1] + " paragraph")

    def _content(self, content: list[Json], label: str) -> None:
        number = 0
        for element in content:
            if "paragraph" in element:
                number += 1
                self._paragraph(element["paragraph"], f"{self.prefix}{label} {number}")
            for row in element.get("table", {}).get("tableRows", []):
                for cell in row.get("tableCells", []):
                    self._content(cell.get("content", []), "table paragraph")

    def _style(self, kind: str, own: Json, key: str) -> Any:
        """The run's own setting, or the paragraph style's, or normal text's."""
        for source in (
            own,
            self.named.get(kind, {}).get("textStyle", {}),
            self.named.get("NORMAL_TEXT", {}).get("textStyle", {}),
        ):
            if source.get(key):
                return source[key]
        return None

    def _paragraph(self, paragraph: Json, where: str) -> None:
        style = paragraph.get("paragraphStyle", {})
        kind = style.get("namedStyleType", "NORMAL_TEXT")
        runs = [e["textRun"] for e in paragraph.get("elements", []) if "textRun" in e]
        text = "".join(r.get("content", "") for r in runs).strip("\n")
        if not text.strip():
            return
        scan_text(self.facts, text, where)
        for run in runs:
            self._run(run, kind, where)
        if kind.startswith("HEADING") and len(text) > LONG_HEADING:
            self.facts.add(
                "long heading", f"over {LONG_HEADING} characters", where=where, snippet=text
            )
        if kind == "NORMAL_TEXT":
            normal = self.named.get(kind, {}).get("paragraphStyle", {})
            spacing = style.get("lineSpacing") or normal.get("lineSpacing") or 100
            self.facts.add("line spacing", f"{spacing / 100:g}", where=where, snippet=text)
        if "bullet" in paragraph:
            self._bullet(paragraph["bullet"], where, text)

    def _run(self, run: Json, kind: str, where: str) -> None:
        text = run.get("content", "")
        n = len(text.strip())
        if not n:
            return
        own = run.get("textStyle", {})
        add = self.facts.add
        font = (self._style(kind, own, "weightedFontFamily") or {}).get("fontFamily", DEFAULT_FONT)
        add("font", font, n, where=where, snippet=text)
        if kind == "NORMAL_TEXT":
            size = (self._style(kind, own, "fontSize") or {}).get("magnitude", DEFAULT_SIZE)
            add("body text size", f"{size:g} pt", n, where=where, snippet=text)
        color = from_google(self._style(kind, own, "foregroundColor"))
        if "link" in own:
            add("link color", color or "no color set", where=where, snippet=text)
        elif color:
            add("text color", color, n, where=where, snippet=text)
        highlight = from_google(own.get("backgroundColor"))
        if highlight:
            add("highlight color", highlight, n, where=where, snippet=text)

    def _bullet(self, bullet: Json, where: str, text: str) -> None:
        level = bullet.get("nestingLevel", 0)
        levels = (
            self.tab.get("lists", {})
            .get(bullet.get("listId"), {})
            .get("listProperties", {})
            .get("nestingLevels", [])
        )
        glyph = levels[level].get("glyphSymbol") if level < len(levels) else None
        if glyph:  # numbered lists and checklists have none
            self.facts.add("bullet", f"level {level + 1}: {glyph}", where=where, snippet=text)
