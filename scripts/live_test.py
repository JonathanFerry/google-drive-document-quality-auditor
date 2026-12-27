"""Prepare and check a test against real Google, in a separate account made for it.

    export DRIVENORM_HOME=~/drivenorm-live-test      # never your normal folder
    python scripts/live_test.py make                 # makes the test files
    python scripts/live_test.py snapshot before.json # writes down what is in the Drive
    python scripts/live_test.py compare before.json after.json

The plan with every step is in docs/live-test.md. `make` refuses an account that holds any file
it did not make, so it can't be pointed at a Drive that somebody uses.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import docx
import openpyxl
import pptx
from docx.shared import Pt
from googleapiclient.http import MediaIoBaseUpload
from openpyxl.styles import Font

from drivenorm import drive
from drivenorm.cli import Session, home
from drivenorm.files import outside_repositories, write_private
from drivenorm.normalize import google
from drivenorm.normalize.book import Book

RULES = Path(__file__).parent.parent / "examples" / "live-test.toml"
MARK = "drivenormLiveTest"  # a property on every file that `make` made
DOC, SHEET, SLIDES, WORD, EXCEL, POWERPOINT = drive.FORMATS
FIELDS = "id,name,mimeType,parents,properties"


def word(paragraphs: list[tuple[str, str]]) -> bytes:
    """A Word file of (text, font)."""
    d = docx.Document()
    for text, font in paragraphs:
        run = d.add_paragraph().add_run(text)
        run.font.name, run.font.size = font, Pt(11)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def excel(cells: dict[str, Any]) -> bytes:
    book = openpyxl.Workbook()
    for at, value in cells.items():
        book.active[at] = value
        book.active[at].font = Font(name="Georgia", size=11)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def powerpoint(text: str) -> bytes:
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, 5_000_000, 1_000_000).text_frame.text = text
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def files() -> list[tuple[str, str, str, bytes]]:
    """(name, type to upload as, type to keep it as, content). All of it is made up."""
    G = "Georgia"
    made = [
        (f"Field Notes #{n}", WORD, DOC, word([(f"Day {n} - the river was high.", G)]))
        for n in range(1, 13)
    ]
    made += [
        ("Trip Report #1", WORD, DOC, word([
            ("The trail is closed — take the bridge — or wait.", G), ("Warm socks", "Arial")])),
        ("Trip Report #2", WORD, DOC, word([("Boats — and oars", G)])),
        ("Trip Report #3", WORD, DOC, word([("Tents — and pegs", G)])),
        ("Trip Report (4)", WORD, DOC, word([("Nothing wrong but the name", G)])),
        ("Packing List #1", EXCEL, SHEET, excel({
            "A1": "Item", "B1": "Note", "A2": "Boots", "B2": "wide — size 44", "A3": "Rope",
            "B3": "20 m"})),
        ("Lookup #1", EXCEL, SHEET, excel({
            "A1": "a — b", "B1": '=IF(A1="a — b","found","lost")'})),
        ("Slides #1", POWERPOINT, SLIDES, powerpoint("One — two")),
        ("Word File #1.docx", WORD, WORD, word([("Plain text — nothing special", G)])),
        ("Word File #2.docx", WORD, WORD, word([("More text — also plain", G)])),
    ]  # fmt: skip
    return made


def everything(d: drive.Drive) -> list[dict[str, Any]]:
    found, page = [], None
    while True:
        answer = d.execute(d.drive.files().list(
            q="'me' in owners and trashed = false", fields=f"nextPageToken,files({FIELDS})",
            pageSize=1000, pageToken=page))  # fmt: skip
        found += answer.get("files", [])
        page = answer.get("nextPageToken")
        if not page:
            return found


def make(session: Session) -> None:
    strange = [f for f in everything(session.drive) if MARK not in f.get("properties", {})]
    if strange:
        raise SystemExit(f"This account holds {len(strange)} files that this test did not make. "
                         "Use a new account that nobody uses for anything else.")  # fmt: skip
    if everything(session.drive):
        raise SystemExit("The test files are there already. Delete them in Drive to start again.")
    writer = session.writer
    mark = {"properties": {MARK: "yes"}}
    body = mark | {"name": "Live test", "mimeType": drive.FOLDER}
    folder = writer.execute(writer.drive.files().create(body=body, fields="id"), once=True)
    for name, sent, kept, data in files():
        media = MediaIoBaseUpload(io.BytesIO(data), mimetype=sent, resumable=False)
        what: dict[str, Any] = mark | {"name": name, "mimeType": kept, "parents": [folder["id"]]}
        writer.execute(writer.drive.files().create(body=what, media_body=media, fields="id"),
                       once=True)  # fmt: skip
        print(f"  made {name}")


def snapshot(session: Session) -> dict[str, Any]:
    """Every file with its place, its texts, and a hash of all that is in it."""
    out = {}
    for f in everything(session.drive):
        said: dict[str, Any] = {k: f.get(k) for k in ("name", "mimeType", "parents")}
        if f["mimeType"].startswith(drive.OFFICE):
            data = session.drive.execute(session.drive.drive.files().get_media(fileId=f["id"]))
            said["content"] = hashlib.sha256(data).hexdigest()
        elif f["mimeType"] in drive.FORMATS:
            model = google.load(session.drive, f)
            said["content"] = model.fingerprint
            if isinstance(model, Book):
                said["texts"] = [f"{model.where(at)}: {c.get('formattedValue', '')}"
                                 for at, c in sorted(model.cells.items())
                                 if c.get("formattedValue")]  # fmt: skip
            else:
                said["texts"] = [f"{p.where}: {p.text}".rstrip() for p in model.paragraphs]
        out[f["id"]] = said
    return out


def compare(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What is different, in words."""
    lines = []
    for fid in sorted(before.keys() | after.keys(), key=lambda i: str((after | before)[i]["name"])):
        old, new = before.get(fid), after.get(fid)
        if not old or not new:
            left = old or new
            assert left
            what = "in the trash or gone" if old else "new"
            lines.append(f"{left['name']}: {what} ({left['mimeType']})")
            continue
        changed = [k for k in old.keys() | new.keys() if old.get(k) != new.get(k)]
        if changed:
            lines.append(f"{old['name']}: {', '.join(sorted(changed))} changed")
            texts = difflib.ndiff(old.get("texts", []), new.get("texts", []))
            lines += [f"    {t}" for t in texts if t[0] in "-+"]
    return lines


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="A test against real Google, in an account of its own.")
    what = p.add_subparsers(dest="what", required=True)
    what.add_parser("make")
    what.add_parser("snapshot").add_argument("file", type=lambda f: Path(f).expanduser())
    both = what.add_parser("compare")
    both.add_argument("before", type=Path)
    both.add_argument("after", type=Path)
    args = p.parse_args(argv)
    if args.what == "compare":
        said = compare(*(json.loads(f.read_text("utf-8")) for f in (args.before, args.after)))
        print("\n".join(said) or "Nothing is different")
        return 0
    if not os.environ.get("DRIVENORM_HOME") or home() == Path.home() / ".config" / "drivenorm":
        raise SystemExit("Set DRIVENORM_HOME to a new folder for this test first")
    session = Session()
    try:
        if args.what == "make":
            make(session)
        else:
            if args.file.exists():
                raise SystemExit(f"{args.file} is there already")
            outside_repositories(args.file)
            write_private(args.file, json.dumps(snapshot(session), indent=1))
            print(f"Saved {args.file}")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
