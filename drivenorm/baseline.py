"""What is normal in one Drive: habits, names and folder structure.

It counts files, not characters, so one long file cannot set the norm. Only
Google files set it. Office files are counted too, because "you have no other
Word files" is worth saying, but they are what gets compared.

A share always has the same two parts: the files that show something, out of the
files that could have shown it. Left out of both are exempt files, files that could
not be read and, for things a file may simply not have, files read only in part.

Files are compared in groups: the files of one type in one folder, all files of that type, and
all files of the Drive. ``Baseline.usual`` says which of them speaks for a file.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from math import sqrt
from typing import NamedTuple

from drivenorm.facts import FileFacts, Place
from drivenorm.features import (
    FOLDER,
    KINDS_WITH,
    NAME_PRESENCE,
    PRESENCE,
    learned_value,
    tracks,
)
from drivenorm.rules import Rules

# (group, track). A group is a kind such as "doc", ANY, or in_folder(). A track is a feature, or
# one level of the bullets.
Key = tuple[str, str]
ANY = "any"  # the Google files of every type together


def in_folder(kind: str, folder: str) -> str:
    """The group of the files of one kind in one folder (by ID)."""
    return f"{kind}/{folder}"


class Norm(NamedTuple):
    """``files`` of ``total`` comparable files have ``value``."""

    value: str
    files: int
    total: int
    group: str = ""  # which files these are


def top(counter: Counter[str]) -> tuple[str, int] | None:
    """The most common value; ties go to the first in the alphabet."""
    live = +counter
    if not live:
        return None
    value = max(sorted(live), key=live.__getitem__)
    return value, live[value]


class Baseline:
    """What was seen in a file, and its name, count as they were learned. Where it is counts as
    it is now: ``places`` says that, because files move and folders get other names after the
    baseline was recorded. So a file is compared with those that are in its folder today, and
    one that was put in an exempt folder no longer counts. Without a place, a file is where it
    was when its facts were read."""

    def __init__(self, rules: Rules, files: Iterable[FileFacts] = (),
                 places: Mapping[str, Place] | None = None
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
                if facts.file_id in self.places:
                    facts = facts.at(Place(*self.places[facts.file_id]))
                self.files[facts.file_id] = facts
                self.names[facts.home] = facts.folder
                self._count(facts, 1)

    def _exempt(self, facts: FileFacts, check: str = "") -> bool:
        path, ids, *_ = self.places.get(facts.file_id, (facts.path, facts.folder_ids))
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
        groups = [facts.kind, ANY]
        if facts.placed:
            groups.append(in_folder(facts.kind, facts.home))
        for feature in PRESENCE:
            # Not finding something in half a file does not show that it is not there.
            if not exempt(feature) and (feature in NAME_PRESENCE or not facts.partial):
                for group in groups:
                    if group != ANY or facts.kind in KINDS_WITH.get(feature, (facts.kind,)):
                        self.could_have[group, feature] += sign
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
                main = top(learned)
                for group in groups:
                    key = (group, track)
                    self.files_with[key] += sign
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

    def total(self, group: str, track: str) -> int:
        """How many files can say something about this: the number every share is out of."""
        feature = track.partition(",")[0]
        return (
            self.could_have[group, feature]
            if feature in PRESENCE
            else self.files_with[group, track]
        )

    def most(self, group: str, track: str) -> Norm:
        """What most files of a group do, whether that is enough to judge by or not."""
        total = self.total(group, track)
        if track.partition(",")[0] in PRESENCE:
            return Norm("none", total - self.files_with[group, track], total, group)
        value, files = top(self.main_value[group, track]) or ("", 0)
        return Norm(value, files, total, group)

    def norm(self, kind: str, track: str) -> Norm | None:
        """The value most files mainly use, if there are enough files to say so. Fewer files
        are enough if every one of them does the same."""
        most, settings = self.most(kind, track), self.rules.settings
        needed = settings.min_files
        if most.files == most.total:
            needed = min(needed, settings.min_folder_files)
        enough = most.total >= max(needed, 1) and most.files / most.total >= settings.norm_share
        return most if enough else None

    def usual(self, facts: FileFacts, track: str) -> tuple[Norm | None, Norm | None]:
        """What this file is compared with: the habit of its folder, and the wider one.

        The wider one is that of all files of its type. If there are too few of them, it is that
        of the whole Drive, but only where the few there are do the same: what holds for
        documents need not hold for spreadsheets."""
        settings = self.rules.settings
        folder = None
        if facts.placed:
            near = self.most(in_folder(facts.kind, facts.home), track)
            if self._is_clear(near):
                folder = near
        wide = self.norm(facts.kind, track)
        few = self.most(facts.kind, track)
        if wide is None and few.total < settings.min_files:
            whole = self.most(ANY, track)
            same = few.value == whole.value and few.files / max(few.total, 1) >= settings.norm_share
            if few.total > 1 and same and whole.total >= settings.min_files and (
                whole.files / whole.total >= settings.folder_share
            ):  # fmt: skip
                wide = whole
        return folder, wide

    def shared_nearby(self, facts: FileFacts, track: str, value: str) -> bool:
        """Do half of the other files in its folder, and more than one, have this too? Then it
        is a habit there, though maybe not a clear one."""
        if not facts.placed:
            return False
        group = in_folder(facts.kind, facts.home)
        using = self.using(group, track, value)
        return using > 1 and using / self.total(group, track) >= 0.5

    def using(self, group: str, track: str, value: str) -> int:
        """How many files have this value. For what a file has or has not: how many have any."""
        if track.partition(",")[0] in PRESENCE:
            return self.files_with[group, track]
        return self.files_using[group, track][value]

    def is_rare(self, files: int, total: int) -> bool:
        return files / total <= self.rules.settings.rare_share

    def is_uncommon(self, files: int, total: int) -> bool:
        """A weaker sign: more files than ``is_rare`` allows, but no more than chance could add
        to a share that is just rare (one standard deviation), and always under a third."""
        rare = self.rules.settings.rare_share
        return files <= rare * total + sqrt(rare * (1 - rare) * total) and files < total / 3

    def _is_clear(self, norm: Norm) -> bool:
        settings = self.rules.settings
        enough = norm.total >= max(settings.min_folder_files, 1)
        return enough and norm.files / norm.total >= settings.folder_share

    def _clear(self, counter: Counter[str]) -> Norm | None:
        best = top(counter)
        norm = Norm(*best, sum(counter.values())) if best else None
        return norm if norm and self._is_clear(norm) else None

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
