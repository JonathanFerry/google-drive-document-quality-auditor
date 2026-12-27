"""What is normal in one Drive: habits, names and folder structure.

It counts files, not characters, so one long file cannot set the norm. Only
Google files set it. Office files are counted too, because "you have no other
Word files" is worth saying, but they are what gets compared.

A share always has the same two parts: the files that show something, out of the
files that could have shown it. Left out of both are exempt files, files that could
not be read and, for things a file may simply not have, files read only in part.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import NamedTuple

from drivenorm.facts import FileFacts
from drivenorm.features import FOLDER, NAME_PRESENCE, PRESENCE, learned_value, tracks
from drivenorm.rules import Rules

Key = tuple[str, str]  # (kind, track). A track is a feature, or one level of the bullets.


class Norm(NamedTuple):
    """``files`` of ``total`` comparable files have ``value``."""

    value: str
    files: int
    total: int


def top(counter: Counter[str]) -> tuple[str, int] | None:
    """The most common value; ties go to the first in the alphabet."""
    live = +counter
    if not live:
        return None
    value = max(sorted(live), key=live.__getitem__)
    return value, live[value]


class Baseline:
    """``places`` says where files are now, if they moved since the baseline was recorded:
    a file that was put in an exempt folder no longer counts."""

    def __init__(self, rules: Rules, files: Iterable[FileFacts] = (),
                 places: Mapping[str, tuple[str, Sequence[str]]] | None = None
                 ) -> None:  # fmt: skip
        self.rules = rules
        self.places = places or {}
        self.files: dict[str, FileFacts] = {}
        self.formats: Counter[str] = Counter()
        self.files_with: Counter[Key] = Counter()
        self.could_have: Counter[Key] = Counter()
        self.files_using: defaultdict[Key, Counter[str]] = defaultdict(Counter)
        self.main_value: defaultdict[Key, Counter[str]] = defaultdict(Counter)
        # Structure. Folders are told apart by their IDs, not by their names.
        self.names: dict[str, str] = {}
        self.folders: Counter[str] = Counter()
        self.folder_styles: defaultdict[str, Counter[str]] = defaultdict(Counter)
        self.category_folders: defaultdict[str, Counter[str]] = defaultdict(Counter)
        for facts in files:
            old = bool(facts.modified) and facts.modified[:10] < rules.settings.learn_since
            if facts.file_id not in self.files and not old and not self._exempt(facts):
                self.files[facts.file_id] = facts
                self.names[facts.home] = facts.folder
                self._count(facts, 1)

    def _exempt(self, facts: FileFacts, check: str = "") -> bool:
        path, ids = self.places.get(facts.file_id, (facts.path, facts.folder_ids))
        return self.rules.exempt(path, check, [facts.file_id, *ids])

    def __len__(self) -> int:
        return len(self.files)

    def _count(self, facts: FileFacts, sign: int) -> None:
        def exempt(check: str) -> bool:
            return self._exempt(facts, check)

        if not exempt("file format"):
            self.formats[facts.format] += sign
        if facts.placed and not exempt("location"):
            self.folders[facts.home] += sign
        if not facts.is_google:
            return
        if facts.placed and facts.category and not exempt("location"):
            self.category_folders[facts.category][facts.home] += sign
        for feature in PRESENCE:
            # Not finding something in half a file does not show that it is not there.
            if not exempt(feature) and (feature in NAME_PRESENCE or not facts.partial):
                self.could_have[facts.kind, feature] += sign
        for feature, raw in facts.counts.items():
            if exempt(feature):
                continue
            if feature in FOLDER:
                for style in raw if facts.placed else ():
                    self.folder_styles[facts.home][style] += sign
                continue
            if feature in PRESENCE and feature not in NAME_PRESENCE and facts.partial:
                continue
            for track, values in tracks(feature, raw).items():
                learned: Counter[str] = Counter()
                for value, n in values.items():
                    learned[learned_value(feature, value)] += n
                key = (facts.kind, track)
                self.files_with[key] += sign
                main = top(learned)
                if main:
                    self.main_value[key][main[0]] += sign
                for value in learned:
                    self.files_using[key][value] += sign

    @contextmanager
    def without(self, file_id: str) -> Iterator[None]:
        """Leave a file out while it is judged, so it is never its own evidence."""
        known = self.files.get(file_id)
        if known:
            self._count(known, -1)
        try:
            yield
        finally:
            if known:
                self._count(known, 1)

    def total(self, kind: str, track: str) -> int:
        """How many files can say something about this: the number every share is out of."""
        feature = track.partition(",")[0]
        return (
            self.could_have[kind, feature] if feature in PRESENCE else self.files_with[kind, track]
        )

    def norm(self, kind: str, track: str) -> Norm | None:
        """The value most files mainly use, if there are enough files to say so."""
        total = self.total(kind, track)
        settings = self.rules.settings
        if total < settings.min_files:
            return None
        if track.partition(",")[0] in PRESENCE:
            best = ("none", total - self.files_with[kind, track])
        else:
            best = top(self.main_value[kind, track]) or ("", 0)
        return Norm(*best, total) if best[1] / total >= settings.norm_share else None

    def using(self, kind: str, track: str, value: str) -> int:
        return self.files_using[kind, track][value]

    def is_rare(self, files: int, total: int) -> bool:
        return files / total <= self.rules.settings.rare_share

    def _clear(self, counter: Counter[str]) -> Norm | None:
        total, best = sum(counter.values()), top(counter)
        settings = self.rules.settings
        if not best or total < settings.min_folder_files or best[1] / total < settings.folder_share:
            return None
        return Norm(*best, total)

    def folder_norm(self, folder: str) -> Norm | None:
        """The name style of a folder (by ID), when it has a clear one."""
        return self._clear(self.folder_styles[folder])

    def home_of(self, category: str) -> Norm | None:
        """The folder of a category such as 'Invoice', when it has a clear home."""
        return self._clear(self.category_folders[category])

    def folder_name(self, folder: str) -> str:
        """Its path, and its ID as well when another folder has the same path."""
        path = self.names.get(folder, folder)
        same = [i for i, name in self.names.items() if name == path]
        return f"{path} (folder ID {folder})" if len(same) > 1 and folder != path else path

    @property
    def loose(self) -> int:
        """Files at the top of the Drive."""
        return sum(n for folder, n in self.folders.items() if not self.names.get(folder))

    def tracks(self, kind: str) -> list[str]:
        """What files of this kind have shown, in a fixed order."""
        return sorted({t for (k, t), n in self.files_with.items() if k == kind and n})
