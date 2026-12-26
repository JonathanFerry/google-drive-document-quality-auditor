"""What is normal in one Drive: habits, names and folder structure.

It counts files, not characters, so one long file cannot set the norm. Only
Google files set it. Office files are counted too, because "you have no other
Word files" is worth saying, but they are what gets compared.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from drivenorm.facts import FileFacts
from drivenorm.features import FOLDER, PRESENCE, learned_value
from drivenorm.rules import Rules

Key = tuple[str, str]  # (kind, feature)


def top(counter: Counter[str]) -> tuple[str, int] | None:
    """The most common value; ties go to the first in the alphabet."""
    live = +counter
    if not live:
        return None
    value = max(sorted(live), key=live.__getitem__)
    return value, live[value]


class Baseline:
    def __init__(self, rules: Rules, files: Iterable[FileFacts] = ()) -> None:
        self.rules = rules
        self.files: dict[str, FileFacts] = {}
        self.formats: Counter[str] = Counter()
        self.kinds: Counter[str] = Counter()
        self.files_with: Counter[Key] = Counter()
        self.files_using: defaultdict[Key, Counter[str]] = defaultdict(Counter)
        self.main_value: defaultdict[Key, Counter[str]] = defaultdict(Counter)
        # Structure
        self.folders: Counter[str] = Counter()
        self.folder_styles: defaultdict[str, Counter[str]] = defaultdict(Counter)
        self.category_folders: defaultdict[str, Counter[str]] = defaultdict(Counter)
        for facts in files:
            if facts.file_id not in self.files:
                self.files[facts.file_id] = facts
                self._count(facts, 1)

    def __len__(self) -> int:
        return len(self.files)

    def _count(self, facts: FileFacts, sign: int) -> None:
        self.formats[facts.format] += sign
        self.folders[facts.folder] += sign
        if not facts.is_google:
            return
        self.kinds[facts.kind] += sign
        for style in facts.counts.get("name style", ()):
            self.folder_styles[facts.folder][style] += sign
        if facts.category:
            self.category_folders[facts.category][facts.folder] += sign
        for feature, raw in facts.counts.items():
            if feature in FOLDER or self.rules.exempt(facts.path, feature):
                continue
            values: Counter[str] = Counter()
            for value, n in raw.items():
                values[learned_value(feature, value)] += n
            key = (facts.kind, feature)
            self.files_with[key] += sign
            main = top(values)
            if main:
                self.main_value[key][main[0]] += sign
            for value in values:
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

    def total(self, kind: str, feature: str) -> int:
        """How many files can say something about this feature."""
        return self.kinds[kind] if feature in PRESENCE else self.files_with[kind, feature]

    def norm(self, kind: str, feature: str) -> tuple[str, float] | None:
        """The value most files mainly use, if there are enough files to say so."""
        total = self.total(kind, feature)
        if total < self.rules.settings.min_files:
            return None
        if feature in PRESENCE:
            share = 1 - self.files_with[kind, feature] / total
            return ("none", share) if share >= self.rules.settings.norm_share else None
        best = top(self.main_value[kind, feature])
        if not best or best[1] / total < self.rules.settings.norm_share:
            return None
        return best[0], best[1] / total

    def share_using(self, kind: str, feature: str, value: str) -> float:
        total = self.total(kind, feature)
        return self.files_using[kind, feature][value] / total if total else 0.0

    def folder_norm(self, folder: str) -> tuple[str, int, int] | None:
        """(name style, files with it, files) when a folder has one clear style."""
        styles = self.folder_styles[folder]
        total, best = sum(styles.values()), top(styles)
        settings = self.rules.settings
        if not best or total < settings.min_folder_files or best[1] / total < 0.8:
            return None
        return best[0], best[1], total

    def home_of(self, category: str) -> tuple[str, int, int] | None:
        """(folder, files there, files) when a category such as 'Invoice' has one home."""
        folders = self.category_folders[category]
        total, best = sum(folders.values()), top(folders)
        settings = self.rules.settings
        if not best or total < settings.min_folder_files or best[1] / total < 0.8:
            return None
        return best[0], best[1], total
