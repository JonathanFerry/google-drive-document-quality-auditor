"""One reader per file format. Each one only counts; none of them judges."""

from __future__ import annotations

from typing import Any

from lxml import etree

LONG_HEADING = 200  # a heading with more characters is probably body text
DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def theme_fonts(part: Any) -> dict[str, str]:
    """{"major": heading font, "minor": body font} from the theme of an Office file."""
    for rel in part.rels.values():
        if rel.reltype.endswith("/theme") and not rel.is_external:
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            root = etree.fromstring(rel.target_part.blob, parser)
            return {
                name: face
                for name in ("major", "minor")
                for latin in root.iterfind(f".//{DRAWING}{name}Font/{DRAWING}latin")
                if (face := latin.get("typeface"))
            }
    return {}
