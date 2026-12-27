"""Google Docs: facts from the JSON that documents.get returns."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from drivenorm.colors import from_google
from drivenorm.facts import FileFacts
from drivenorm.readers import LONG_HEADING
from drivenorm.text import TYPED_LINE, TypedBullets, scan_text

Json = dict[str, Any]
DEFAULT_FONT = "Arial"
DEFAULT_SIZE = 11


def read(doc: Json, facts: FileFacts) -> FileFacts:
    tabs = list(_tabs(doc.get("tabs", [])))
    for tab in tabs:
        title = tab.get("tabProperties", {}).get("title", "")
        tab_id = tab.get("tabProperties", {}).get("tabId", "")
        facts.here = f"?tab={tab_id}" if tab_id else ""
        label = title if len(tabs) == 1 else "one of several"
        facts.add("tab name", label, where="tab name", snippet=title)
        if len(tabs) > 1 and title:
            facts.add("several tab names", title, where="tab name", snippet=title)
        _DocTab(facts, tab.get("documentTab", {}), title if len(tabs) > 1 else "").read()
    if not tabs:  # an answer without tabs content has the body at the top
        _DocTab(facts, doc, "").read()
    return facts


def _tabs(tabs: list[Json]) -> Iterator[Json]:
    for tab in tabs:
        yield tab
        yield from _tabs(tab.get("childTabs", []))


def heading_without_text(paragraph: Json) -> str:
    """What stands in a heading that has no words, or "" if it is a real one. Google shows
    such a line in the outline, or gives what follows the look of a heading."""
    if not paragraph.get("paragraphStyle", {}).get("namedStyleType", "").startswith("HEADING"):
        return ""
    elements = paragraph.get("elements", [])
    text = "".join(e.get("textRun", {}).get("content", "") for e in elements)
    if text.strip():
        return "typed line" if TYPED_LINE.fullmatch(text) else ""
    others = {k for e in elements for k in e if k not in ("startIndex", "endIndex", "textRun")}
    if "horizontalRule" in others:
        return "horizontal line"
    if others <= {"inlineObjectElement"}:
        return "picture" if others else "empty"
    return ""  # an equation or a chip says something


def _has_border(style: Json) -> bool:
    return any(
        style.get(side, {}).get("width", {}).get("magnitude")
        for side in ("borderTop", "borderBottom", "borderBetween")
    )


def _is_line(table: Json) -> bool:
    """A table of one cell with nothing in it, not even a picture. With more cells it can be
    a form to fill in."""
    rows = table.get("tableRows", [])
    inside = [
        element
        for row in rows
        for cell in row.get("tableCells", [])
        for block in cell.get("content", [])
        for element in block.get("paragraph", {"elements": [{"table": {}}]}).get("elements", [])
    ]
    return len(rows) == 1 == len(rows[0].get("tableCells", [])) and all(
        "textRun" in e and not e["textRun"].get("content", "").strip() for e in inside
    )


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
        start = self.facts.here
        self._content(self.tab.get("body", {}).get("content", []), "paragraph")
        self.facts.here = start  # what follows is not below the last heading
        for part in ("headers", "footers", "footnotes"):
            for section in self.tab.get(part, {}).values():
                self._content(section.get("content", []), part[:-1] + " paragraph", False)

    def _content(self, content: list[Json], label: str, body: bool = True) -> None:
        number = 0
        typed = TypedBullets(self.facts)
        for element in content:
            if "paragraph" in element:
                number += 1
                where = f"{self.prefix}{label} {number}"
                heading = element["paragraph"].get("paragraphStyle", {}).get("headingId")
                if heading and body:  # Google has links to headings, but not to paragraphs
                    self.facts.here = f"{self.facts.here.partition('#')[0]}#heading={heading}"
                self._paragraph(element["paragraph"], where, typed)
            else:
                typed.end()
            if "table" in element and _is_line(element["table"]):
                where = f"{self.prefix}after {label} {number}" if number else f"{self.prefix}top"
                self.facts.add("separator", "empty table", where=where)
            for row in element.get("table", {}).get("tableRows", []):
                for cell in row.get("tableCells", []):
                    self._content(cell.get("content", []), "table paragraph", body)
        typed.end()

    def _style(self, kind: str, own: Json, key: str) -> Any:
        """The run's own setting, or the paragraph style's, or normal text's."""
        for source in (
            own,
            self.named.get(kind, {}).get("textStyle", {}),
            self.named.get("NORMAL_TEXT", {}).get("textStyle", {}),
        ):
            if source.get(key) or (source is own and key == "foregroundColor" and key in own):
                return source[key]
        return None

    def _paragraph(self, paragraph: Json, where: str, typed: TypedBullets) -> None:
        style = paragraph.get("paragraphStyle", {})
        kind = style.get("namedStyleType", "NORMAL_TEXT")
        runs = [e["textRun"] for e in paragraph.get("elements", []) if "textRun" in e]
        text = "".join(r.get("content", "") for r in runs).strip("\n")
        odd = heading_without_text(paragraph)
        if odd:
            self.facts.add("heading without text", odd, where=where, snippet=text)
        if _has_border(style):
            what = "border under or over text" if text.strip() else "border of an empty line"
            self.facts.add("separator", what, where=where, snippet=text)
        typed.paragraph(text, where, "bullet" in paragraph)
        if not text.strip():
            return
        if TYPED_LINE.fullmatch(text):
            self.facts.add("separator", "typed line", where=where, snippet=text)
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
            if not self._style(kind, own, "underline"):
                add("link without underline", "no underline", where=where, snippet=text)
        elif color:
            add("text color", color, n, where=where, snippet=text)
        elif "foregroundColor" in own:  # there, but with nothing in it
            add("unresolved color", "text color set to nothing", where=where, snippet=text)
        highlight = from_google(own.get("backgroundColor"))
        if highlight:
            add("highlight color", highlight, n, where=where, snippet=text)

    def _bullet(self, bullet: Json, where: str, text: str) -> None:
        color = from_google(bullet.get("textStyle", {}).get("foregroundColor"))
        if color:
            self.facts.add("bullet color", color, where=where, snippet=text)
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
