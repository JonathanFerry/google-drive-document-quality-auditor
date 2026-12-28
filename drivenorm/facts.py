"""What one file looks like: countable facts, with one example of each."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple

SNIPPET_LENGTH = 80
# Your files can be in a folder that someone shared with you. That is not the top of yours,
# and two such files need not be in the same folder.
OUTSIDE = "(outside My Drive)"


def clip(text: str, length: int = SNIPPET_LENGTH) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else text[: length - 1] + "…"


def snippet_around(text: str, start: int) -> str:
    """A short piece of ``text`` with the character at ``start`` in it."""
    return clip(text[max(0, start - 30) : start + 50])


class Place(NamedTuple):
    """Where a file is, as Google said when it was last looked up."""

    path: str
    folder_ids: Sequence[str] = ()  # the nearest first
    name: str = ""  # the last part of the path, which can have a slash in it


@dataclass
class FileFacts:
    """Counts per feature. ``counts["dash"]["em dash"] == 14`` means 14 em dashes."""

    file_id: str
    name: str
    kind: str  # "doc", "sheet" or "slide": what it is compared with
    format: str  # "Google Doc", "Word", "Excel", ...
    path: str = ""
    url: str = ""
    modified: str = ""
    counts: dict[str, Counter[str]] = field(default_factory=dict)
    examples: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)
    in_drive: bool = True
    notes: list[str] = field(default_factory=list)  # what could not be read
    # The folders around it, the nearest first. Two folders can have the same name, so
    # these say which one it is in, and the path is only for showing.
    folder_ids: list[str] = field(default_factory=list)
    # For each example the end of a link that opens it, if Google has one for that place.
    anchors: dict[str, dict[str, str]] = field(default_factory=dict)
    here: str = ""  # the one of the place that a reader is at

    def add(
        self, feature: str, value: str, n: int = 1, *, where: str = "", snippet: str = "",
        anchor: str | None = None,
    ) -> None:  # fmt: skip
        if n <= 0:
            return
        self.counts.setdefault(feature, Counter())[value] += n
        examples = self.examples.setdefault(feature, {})
        if value not in examples:
            examples[value] = (where, clip(snippet))
            if at := self.here if anchor is None else anchor:
                self.anchors.setdefault(feature, {})[value] = at

    def saw(self, where: str, text: str) -> None:
        """Every reader says here what it read. Only a conversion keeps it, to compare."""

    def tinted(self) -> None:
        """The text that was added last has a color of the template."""

    @property
    def folder(self) -> str:
        # A Drive name may contain a slash, so the name is cut off, not split off.
        return self.path.removesuffix(self.name).rstrip("/")

    def at(self, place: Place) -> FileFacts:
        """The same facts about a file that is somewhere else by now. What was seen in it, and
        its name, stay as they were read."""
        folder = place.path.removesuffix(place.name or self.name).rstrip("/")
        path = f"{folder}/{self.name}" if folder else self.name
        return replace(self, path=path, folder_ids=list(place.folder_ids))

    @property
    def home(self) -> str:
        """What tells its folder from every other one."""
        return self.folder_ids[0] if self.folder_ids else self.folder

    @property
    def ids(self) -> list[str]:
        """What a rule for "id:..." is compared with."""
        return [self.file_id, *self.folder_ids]

    @property
    def placed(self) -> bool:
        """Is it in a folder that can be compared with others?"""
        return self.in_drive and not (self.path + "/").startswith(f"{OUTSIDE}/")

    @property
    def category(self) -> str:
        """'Invoice' in 'Invoice: March'."""
        head, colon, _ = self.name.partition(": ")
        return head if colon else ""

    @property
    def partial(self) -> bool:
        """Something in the file was not read, so "it has none" cannot be said of it."""
        return bool(self.notes)

    @property
    def is_google(self) -> bool:
        return self.format.startswith("Google")

    def to_json(self) -> str:
        kept = {k: v for k, v in self.__dict__.items() if k != "here"}
        return json.dumps(kept, ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> FileFacts:
        data = json.loads(raw)
        data["counts"] = {k: Counter(v) for k, v in data["counts"].items()}
        data["examples"] = {
            f: {v: (e[0], e[1]) for v, e in by_value.items()}
            for f, by_value in data["examples"].items()
        }
        return cls(**data)
