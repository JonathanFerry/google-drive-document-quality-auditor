"""Pick the reader for an Office file by its name, and refuse what is unsafe to open."""

from __future__ import annotations

import hashlib
import zipfile
from io import BytesIO
from pathlib import Path

from drivenorm.facts import FileFacts
from drivenorm.readers import excel, powerpoint, word
from drivenorm.text import scan_name

FORMATS = {
    ".docx": ("doc", "Word"),
    ".xlsx": ("sheet", "Excel"),
    ".pptx": ("slide", "PowerPoint"),
}
MAX_BYTES = 50_000_000
MAX_UNPACKED = 300_000_000  # an Office file is a zip; a small one can unpack to a huge one
MAX_PARTS = 20_000
# Reading XML takes 10 to 30 times its size in memory. Pictures are never unpacked.
MAX_XML = 40_000_000


class Unreadable(ValueError):
    """The file is not one this version can read."""


def _check_zip(data: bytes) -> None:
    """Python's zip reader never unpacks more than the size declared here."""
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            parts = archive.infolist()
            if len(parts) <= MAX_PARTS:
                xml = sum(p.file_size for p in parts if _may_be_xml(archive, p))
    except zipfile.BadZipFile as error:
        raise Unreadable("damaged, protected by a password, or not an Office file") from error
    if len(parts) > MAX_PARTS or sum(p.file_size for p in parts) > MAX_UNPACKED:
        raise Unreadable("unpacks to far more than a normal document")
    if xml > MAX_XML:
        raise Unreadable(f"holds more than {MAX_XML / 10**6:g} MB of XML, too much for the memory")


def _may_be_xml(archive: zipfile.ZipFile, part: zipfile.ZipInfo) -> bool:
    """By its first bytes, because the name of a part can say anything."""
    with archive.open(part) as source:
        start = source.read(64).lstrip(b"\xef\xbb\xbf\xff\xfe\0 \t\r\n")
    return not start or start.startswith(b"<")


def read_office(data: bytes, facts: FileFacts, max_rows: int) -> FileFacts:
    scan_name(facts)
    try:
        _check_zip(data)
        source = BytesIO(data)
        if facts.format == "Word":
            return word.read(source, facts)
        if facts.format == "PowerPoint":
            return powerpoint.read(source, facts)
        return excel.read(source, facts, max_rows)
    except Unreadable as error:
        raise Unreadable(f"{facts.name}: could not be read: {error}") from error
    except Exception as error:  # a damaged file can fail anywhere in the parser
        raise Unreadable(f"{facts.name}: could not be read ({type(error).__name__})") from error


def new_facts(path: Path) -> FileFacts:
    """An Office file on this computer, not read yet. Its ID comes from its name and
    contents, so a report does not give away where on this computer it was."""
    if path.suffix.lower() not in FORMATS:
        raise Unreadable(f"{path.name}: only {', '.join(FORMATS)} files can be read from disk")
    kind, fmt = FORMATS[path.suffix.lower()]
    digest = hashlib.sha256(path.name.encode() + b"\0")
    with path.open("rb") as source:
        while block := source.read(1 << 20):
            digest.update(block)
    file_id = f"local:{digest.hexdigest()[:16]}"
    return FileFacts(file_id, path.name, kind, fmt, path=path.name, in_drive=False)


def read_path(path: Path, max_rows: int) -> FileFacts:
    facts = new_facts(path)
    if path.stat().st_size > MAX_BYTES:
        raise Unreadable(f"{path.name}: larger than {MAX_BYTES // 10**6} MB")
    return read_office(path.read_bytes(), facts, max_rows)
