"""Compare a file with a person's rules, then with the baseline of their Drive.

Only a rule can make something "to fix". What the baseline finds is unusual, which
is not the same as wrong, so it is never more than "to review".
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase

from drivenorm.baseline import Baseline
from drivenorm.facts import FileFacts
from drivenorm.features import COLOR, FOLDER, PRESENCE, learned_value, tracks
from drivenorm.rules import Rules

KIND_NAMES = {"doc": "Google Docs", "sheet": "Google Sheets", "slide": "Google Slides files"}
SINGULAR = {"doc": "Google Doc", "sheet": "Google Sheet", "slide": "Google Slides file"}
LEVELS = ("fix", "review", "info")
RULE, LEARNED, NOTE = "your rule", "baseline", "note"
THIN = "not enough to judge"


@dataclass(frozen=True)
class Finding:
    name: str
    folder: str
    level: str  # "fix", "review" or "info"
    feature: str
    found: str
    evidence: str
    advice: str
    basis: str  # "your rule", "baseline" or "note"
    where: str = ""
    snippet: str = ""
    url: str = ""
    file_id: str = ""
    modified: str = ""
    value: str = ""  # what was found, without the count

    @property
    def finding_id(self) -> str:
        """The same in every run, as long as the file still has the same deviation."""
        parts = (self.file_id or f"{self.folder}/{self.name}", self.feature, self.value, self.basis)
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:12]


def percent(share: float) -> str:
    """Never rounds nearly all up to all, or hardly any down to none."""
    if 0 < share < 0.01:
        return "under 1%"
    if 0.99 < share < 1:
        return "over 99%"
    return f"{share:.0%}"


def files(n: int, kind: str) -> str:
    return f"{n:,} {SINGULAR[kind] if n == 1 else KIND_NAMES[kind]}"


def share(n: int, total: int, kind: str) -> str:
    """'39 of 40 comparable Google Docs (98%)'. Comparable: not this file, not exempt,
    read, and showing the feature. A share is never given without its numbers."""
    return f"{n:,} of {total:,} comparable {KIND_NAMES[kind]} ({percent(n / total)})"


BY_CHARACTER = {"font", "body text size", "text color", "highlight color"}


def amount(feature: str, kind: str, n: int) -> str:
    """Documents and slides count these by character, everything else by occurrence."""
    if kind != "sheet" and feature in BY_CHARACTER:
        return f"{n:,} character{'' if n == 1 else 's'}"
    return "once" if n == 1 else f"{n:,} times"


class _File:
    """One file being judged. The baseline must already leave it out."""

    def __init__(self, facts: FileFacts, baseline: Baseline) -> None:
        self.facts, self.baseline, self.rules = facts, baseline, baseline.rules

    def exempt(self, check: str) -> bool:
        return self.rules.exempt(self.facts.path, check)

    def finding(self, level: str, feature: str, found: str, evidence: str, advice: str,
                basis: str, value: str = "") -> Finding:  # fmt: skip
        f = self.facts
        where, snippet = f.examples.get(feature, {}).get(value, ("", ""))
        return Finding(f.name, f.folder, level, feature, found, evidence, advice, basis, where,
                       snippet, f.url, f.file_id, f.modified, value or found)  # fmt: skip

    def said(self, feature: str, value: str, n: int) -> str:
        return f"{value} ({amount(feature, self.facts.kind, n)})"

    def all(self) -> Iterator[Finding]:
        if not self.facts.is_google and not self.exempt("file format"):
            yield self.format()
        thin: list[str] = []
        place = [] if self.exempt("location") else list(self.place())
        for feature, values in self.facts.counts.items():
            if self.exempt(feature):
                continue
            rules = self.rules.find(self.facts.kind, self.facts.path, feature)
            if rules:
                yield from self.by_rule(feature)
            # "Only these" settles a feature. "Never these" leaves the other values open.
            if any(r.allowed is not None for r in rules):
                continue
            if feature in FOLDER:
                if not place:  # the names of a folder it is not at home in say nothing
                    yield from self.name_style()
                continue
            for track, part in tracks(feature, values).items():
                if self.baseline.total(self.facts.kind, track) < self.rules.settings.min_files:
                    thin.append(track)
                else:
                    yield from self.by_baseline(feature, track, part)
        yield from place
        if thin:
            kind = KIND_NAMES[self.facts.kind]
            few = f"Fewer than {self.rules.settings.min_files} comparable {kind}"
            yield self.finding("info", THIN, ", ".join(sorted(thin)), few, "", NOTE)
        for note in self.facts.notes:
            yield self.finding("info", "not fully checked", note, "", "Check the rest yourself",
                               NOTE)  # fmt: skip

    def format(self) -> Finding:
        f = self.facts
        same = self.baseline.formats[f.format]
        google = self.baseline.formats[SINGULAR[f.kind].removesuffix(" file")]
        evidence = (
            f"Your baseline has {same or 'no'} other {f.format} file{'' if same == 1 else 's'} "
            f"and {files(google, f.kind)}"
        )
        convert = google > same
        advice = f"Consider converting it to a {SINGULAR[f.kind]}" if convert else ""
        return self.finding("review" if convert else "info", "file format", f.format, evidence,
                            advice, LEARNED if convert else NOTE)  # fmt: skip

    def by_rule(self, feature: str) -> Iterator[Finding]:
        kind = self.facts.kind
        rules = self.rules.find(kind, self.facts.path, feature)
        for value, n in _by_count(self.facts.counts[feature]):
            broken = next((r for r in rules if r.breaks(value)), None)
            if not broken:
                continue
            evidence = "Your rule"
            if feature not in COLOR and feature not in FOLDER:
                (track,) = tracks(feature, {value: n})
                total = self.baseline.total(kind, track)
                using = self.baseline.using(kind, track, learned_value(feature, value))
                if total:
                    evidence += f"; {share(using, total, kind)} also have this"
            yield self.finding(broken.level, feature, self.said(feature, value, n), evidence,
                               broken.advice or self.rule_advice(broken.allowed), RULE,
                               value)  # fmt: skip

    @staticmethod
    def rule_advice(allowed: tuple[str, ...] | None) -> str:
        if allowed is None:
            return "Change it"
        return f"Use {' or '.join(allowed)}" if allowed else "Remove it"

    def by_baseline(self, feature: str, track: str, values: Counter[str]) -> Iterator[Finding]:
        kind = self.facts.kind
        norm = self.baseline.norm(kind, track)
        if norm is None:
            return  # this Drive has no single habit here
        rules = self.rules.find(kind, self.facts.path, feature)
        if any(r.breaks(norm.value) for r in rules):
            return  # the common habit is the wrong one, so it is no measure for the rest
        most = share(norm.files, norm.total, kind)
        for value, n in _by_count(values):
            if any(r.breaks(value) for r in rules):
                continue  # already reported
            if feature in PRESENCE:
                if self.baseline.is_rare(norm.total - norm.files, norm.total):
                    yield self.finding("review", feature, self.said(feature, value, n),
                                       f"{most} have none",
                                       "Remove or fix it, unless it is deliberate", LEARNED,
                                       value)  # fmt: skip
                continue
            learned = learned_value(feature, value)
            used = self.baseline.using(kind, track, learned)
            if learned != norm.value and self.baseline.is_rare(used, norm.total):
                others = "none use" if not used else "1 uses" if used == 1 else f"{used:,} use"
                evidence = f"{most} mainly use {norm.value}; {others}"
                yield self.finding("review", feature, self.said(feature, value, n),
                                   f"{evidence} {learned}",
                                   f"Use {norm.value}, unless this is deliberate", LEARNED,
                                   value)  # fmt: skip

    def name_style(self) -> Iterator[Finding]:
        norm = self.baseline.folder_norm(self.facts.folder) if self.facts.in_drive else None
        (style,) = self.facts.counts["name style"]
        if norm and norm.value != style:
            evidence = (
                f"{norm.files:,} of the {norm.total:,} other files in this folder are named "
                f"'{norm.value}'"
            )
            yield self.finding("review", "name style", style, evidence,
                               f"Rename it to match '{norm.value}', unless this is deliberate",
                               LEARNED, style)  # fmt: skip

    def place(self) -> Iterator[Finding]:
        f = self.facts
        here = (f.folder or "the top of the Drive") if f.in_drive else "not in your Drive yet"
        wanted = [p.folder for p in self.rules.places if fnmatchcase(f.name, p.name)]
        if wanted:
            if not (f.in_drive and any(fnmatchcase(f.folder, folder) for folder in wanted)):
                yield self.finding("fix", "location", here, "Your rule",
                                   f"Put it in {' or '.join(wanted)}", RULE)  # fmt: skip
            return
        home = self.baseline.home_of(f.category) if f.category else None
        if home and (home.value != f.folder or not f.in_drive):
            where = home.value or "the top of the Drive"
            evidence = (
                f"{home.files:,} of your {home.total:,} other '{f.category}: …' files are in "
                f"{where}"
            )
            yield self.finding("review", "location", here, evidence,
                               f"Consider putting it in {where}", LEARNED)  # fmt: skip
        elif f.in_drive and not f.folder:
            loose = self.baseline.folders[""]
            total = sum(self.baseline.folders.values())
            enough = total >= self.rules.settings.min_files
            if enough and self.baseline.is_rare(loose, total):
                evidence = f"{total - loose:,} of your {total:,} other files are in a folder"
                yield self.finding("review", "location", here, evidence,
                                   "Consider moving it to a folder", LEARNED)  # fmt: skip


def _by_count(values: Counter[str]) -> list[tuple[str, int]]:
    """Most common first; ties in alphabetical order, so a report is the same every time."""
    return sorted(values.items(), key=lambda pair: (-pair[1], pair[0]))


def compare(facts: FileFacts, baseline: Baseline, *, thin: bool = True) -> list[Finding]:
    """``thin=False`` leaves out "not enough to judge", which would repeat for every file."""
    if baseline.rules.exempt(facts.path):
        return []
    with baseline.without(facts.file_id):
        found = [f for f in _File(facts, baseline).all() if thin or f.feature != THIN]
    return sorted(found, key=lambda f: LEVELS.index(f.level))


def duplicate_names(targets: Iterable[FileFacts], rules: Rules) -> list[Finding]:
    """Files of one kind with the same name in the same folder."""
    groups: defaultdict[tuple[str, str], list[FileFacts]] = defaultdict(list)
    for f in targets:
        if not rules.exempt(f.path) and not rules.exempt(f.path, "duplicate name"):
            groups[f.path.casefold(), f.kind].append(f)
    return [
        Finding(f.name, f.folder, "review", "duplicate name", f"{len(group)} files",
                "They have the same name and folder", "Check whether each one is needed", NOTE,
                url=f.url, file_id=f.file_id, modified=f.modified, value="duplicate")
        for group in groups.values() if len(group) > 1 for f in group
    ]  # fmt: skip
