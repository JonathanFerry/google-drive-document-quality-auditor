"""Pick the reader for an Office file by its name."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from drivenorm.facts import FileFacts
from drivenorm.readers import excel, powerpoint, word
from drivenorm.text import scan_name

FORMATS = {".docx": ("doc", "Word"), ".xlsx": ("sheet", "Excel"), ".pptx": ("slide", "PowerPoint")}


class Unreadable(ValueError):
    """The file is not one this version can read."""


def read_office(data: bytes, facts: FileFacts, max_rows: int) -> FileFacts:
    scan_name(facts)
    try:
        if facts.format == "Word":
            return word.read(BytesIO(data), facts)
        if facts.format == "PowerPoint":
            return powerpoint.read(BytesIO(data), facts)
        return excel.read(BytesIO(data), facts, max_rows)
    except Exception as error:  # a damaged file can fail anywhere in the parser
        raise Unreadable(f"{facts.name}: could not be read ({type(error).__name__})") from error


def read_path(path: Path, max_rows: int) -> FileFacts:
    if path.suffix.lower() not in FORMATS:
        raise Unreadable(f"{path.name}: only {', '.join(FORMATS)} files can be read from disk")
    kind, fmt = FORMATS[path.suffix.lower()]
    facts = FileFacts(str(path.resolve()), path.name, kind, fmt, path=path.name, in_drive=False)
    return read_office(path.read_bytes(), facts, max_rows)
