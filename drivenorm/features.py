"""What is checked, and how a baseline learns each part.

habit     Files choose between values (Arial or Georgia). A file is reported
          when it uses a value that few others use and there is a clear norm.
presence  Something a file has or has not (an error cell). It is reported when
          few files have it. If most files have it, that is normal here.
color     Like a habit, but only "from Google's picker" or "custom" is learned:
          one file's shade of blue says nothing about another's.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping

from drivenorm.colors import GOOGLE_PALETTE

HABIT = {
    "dash": "Dashes: hyphen, en dash, em dash, minus sign",
    "quotes": "Straight or curly quotes",
    "arrow": "Arrows typed as -> or ==>, or as symbols",
    "font": "Font of the text",
    "font of empty cells": "Font set on cells with nothing in them",
    "body text size": "Text size in documents",
    "text size": "Text size in spreadsheets",
    "line spacing": "Line spacing of normal text",
    "bullet": "Bullet symbol at each list level",
    "link color": "Color of links",
    "row height": "Height of spreadsheet rows",
    "tab name": "Name of a document's only tab",
    "several tab names": "Name of each tab of a document with more than one",
    "name separator": "How a file name splits category and title",
    "name numbering": "How numbered files are written: #1, - 1, - #1, (1) or #1 without a space",
    "dash in name": "Dashes in file names",
}
PRESENCE = {
    "hidden character": "No-break spaces, zero-width spaces and the like",
    "box symbol": "Box characters such as □ and ❏",
    "placeholder": "Tags such as [TBD]",
    "long heading": "Headings long enough to be body text",
    "heading without text": "Headings that hold only a line, a picture or nothing",
    "separator": "Dividing lines made of borders, empty tables or typed characters",
    "typed bullet": "Bullets typed by hand at the start of a line, such as • or -",
    "unresolved color": "Text or cells with a theme color that is not one of Google's, or none",
    "link without underline": "Links that lack the underline that Google gives them",
    "yes/no text": "Columns of X, yes, no, + or - that could be checkboxes",
    "error cell": "Cells that show an error, or say ERROR or #REF!",
    "narrow column": "Columns that are narrower than their heading",
    "unused grid": "Empty rows and columns after the data",
    "import note": "Notes left behind by an Excel import",
    "import comment": "Comments left behind by an Excel import",
    "name extension": "Office extensions on Google files",
    "name marker": "Marks on a file name, such as a * at the end, [TBD] or Copy of",
    "name spacing": "Extra spaces in a file name",
}
COLOR = {
    "text color": "Color of text",
    "highlight color": "Highlight color in documents and slides",
    "bullet color": "Color of bullets and list numbers",
    "cell color": "Fill color of cells",
    "conditional formatting color": "Colors set by conditional formatting and color scales",
}
# Judged against the file's own folder, not the whole Drive.
FOLDER = {"name style": "The shape of names in one folder, such as 'Category: Title'"}

FEATURES = HABIT | PRESENCE | COLOR | FOLDER
# Different on purpose from file to file, so only a rule can say that a value is wrong.
RULE_ONLY = frozenset({"several tab names"})
# What only some kinds of file can have. Everything else is read in all of them.
KINDS_WITH = {
    "body text size": ("doc",),
    "line spacing": ("doc",),
    "tab name": ("doc",),
    "several tab names": ("doc",),
    "long heading": ("doc",),
    "heading without text": ("doc",),
    "separator": ("doc",),
    "typed bullet": ("doc", "slide"),
    "bullet": ("doc", "slide"),
    "link without underline": ("doc", "slide"),
    "bullet color": ("doc", "slide"),
    "highlight color": ("doc", "slide"),
    **dict.fromkeys(
        ("text size", "row height", "font of empty cells", "cell color", "yes/no text",
         "conditional formatting color", "error cell", "unused grid", "import note",
         "import comment", "narrow column"),
        ("sheet",),
    ),
}  # fmt: skip
# Checks that are not counted in a file but can be exempted like the rest.
STRUCTURE = {
    "file format": "Word, Excel or PowerPoint in a Drive of Google files",
    "location": "A file away from the folder of its kind",
    "duplicate name": "Two files with the same name in the same folder",
}
CHECKS = FEATURES | STRUCTURE
# Read from the file's name, whatever becomes of its content.
NAME_CHECKS = frozenset({"dash in name", *(f for f in FEATURES if f.startswith("name "))})
# An Office file has no document tabs, is supposed to end in .docx, and has no fixed grid. The
# others are not read from Office files.
GOOGLE_ONLY = frozenset({
    "tab name", "several tab names", "name extension", "unused grid", "narrow column",
    "import comment", "heading without text", "separator", "bullet color", "unresolved color",
    "link without underline",
})  # fmt: skip
# These are read from the name, so a file that was read in part still shows them.
NAME_PRESENCE = frozenset({"name extension", "name marker", "name spacing"})

PICKER, CUSTOM = "a color from Google's picker", "a custom color"
# What Google's own menus for conditional formatting and for color scales start with.
CONDITIONAL_DEFAULTS = frozenset({"#b7e1cd", "#f4c7c3", "#fce8b2", "#57bb8a", "#e67c73", "#ffd666"})


def learned_value(feature: str, value: str) -> str:
    """The value as the baseline counts it."""
    if feature in COLOR:
        return PICKER if value in GOOGLE_PALETTE | CONDITIONAL_DEFAULTS else CUSTOM
    return value


def marked(value: str) -> str:
    """Tags in brackets are one habit, whatever they say. Every other mark is one of its own."""
    return "tag in brackets" if value[:1] in "[(" else value


def tracks(feature: str, values: Mapping[str, int]) -> dict[str, Counter[str]]:
    """What is compared with what. Each bullet level has a habit of its own: "level 2: ○"
    is no deviation from "level 1: ●". Every other feature is one track."""
    found: dict[str, Counter[str]] = {}
    if feature == "name marker":
        for value, n in sorted(values.items()):
            found.setdefault(f"{feature}, {marked(value)}", Counter())[value] += n
        return found
    if feature != "bullet":
        return {feature: Counter(values)}
    for value, n in sorted(values.items()):
        level = value.partition(":")[0]
        found.setdefault(f"bullet, {level}", Counter())[value] += n
    return found
