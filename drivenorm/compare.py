"""Compare a file with a person's rules, then with the baseline of their Drive."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase

from drivenorm.baseline import Baseline
from drivenorm.facts import FileFacts
from drivenorm.features import COLOR, FOLDER, PRESENCE, learned_value

KIND_NAMES = {"doc": "Google Docs", "sheet": "Google Sheets", "slide": "Google Slides files"}
SINGULAR = {"doc": "Google Doc", "sheet": "Google Sheet", "slide": "Google Slides file"}
LEVELS = ("fix", "review", "info")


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


def percent(share: float) -> str:
    """Never rounds nearly all up to all, or hardly any down to none."""
    if 0 < share < 0.01:
        return "under 1%"
    if 0.99 < share < 1:
        return "over 99%"
    return f"{share:.0%}"


def files(n: int, kind: str) -> str:
    return f"{n:,} {SINGULAR[kind] if n == 1 else KIND_NAMES[kind]}"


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

    def finding(self, level: str, feature: str, found: str, evidence: str, advice: str,
                basis: str, value: str = "") -> Finding:  # fmt: skip
        f = self.facts
        where, snippet = f.examples.get(feature, {}).get(value, ("", ""))
        return Finding(f.name, f.folder, level, feature, found, evidence, advice, basis, where,
                       snippet, f.url)  # fmt: skip

    def said(self, feature: str, value: str, n: int) -> str:
        return f"{value} ({amount(feature, self.facts.kind, n)})"

    def all(self) -> Iterator[Finding]:
        if not self.facts.is_google:
            yield self.format()
        thin: list[str] = []
        for feature in self.facts.counts:
            if self.rules.exempt(self.facts.path, feature):
                continue
            rules = self.rules.find(self.facts.kind, self.facts.path, feature)
            if rules:
                yield from self.by_rule(feature)
            # "Only these" settles a feature. "Never these" leaves the other values open.
            if any(r.allowed is not None for r in rules):
                continue
            if feature in FOLDER:
                yield from self.name_style()
            elif self.baseline.total(self.facts.kind, feature) < self.rules.settings.min_files:
                thin.append(feature)
            else:
                yield from self.by_baseline(feature)
        yield from self.place()
        if thin:
            kind = KIND_NAMES[self.facts.kind]
            few = f"Fewer than {self.rules.settings.min_files} other {kind} to compare with"
            yield self.finding("info", "not enough to judge", ", ".join(sorted(thin)), few, "",
                               "note")  # fmt: skip
        for note in self.facts.notes:
            yield self.finding("info", "not fully checked", note, "", "Check the rest yourself",
                               "note")  # fmt: skip

    def format(self) -> Finding:
        f = self.facts
        same = self.baseline.formats[f.format]
        google = self.baseline.formats[SINGULAR[f.kind].removesuffix(" file")]
        evidence = (
            f"Your Drive has {same or 'no'} other {f.format} file{'' if same == 1 else 's'} "
            f"and {files(google, f.kind)}"
        )
        convert = google > same
        advice = f"Convert it to a {SINGULAR[f.kind]}" if convert else ""
        return self.finding("review" if convert else "info", "file format", f.format, evidence,
                            advice, "baseline")  # fmt: skip

    def by_rule(self, feature: str) -> Iterator[Finding]:
        kind = self.facts.kind
        rules = self.rules.find(kind, self.facts.path, feature)
        for value, n in self.facts.counts[feature].most_common():
            broken = next((r for r in rules if r.breaks(value)), None)
            if not broken:
                continue
            total = self.baseline.total(kind, feature)
            using = self.baseline.files_using[kind, feature][learned_value(feature, value)]
            evidence = "Your rule"
            if total and feature not in COLOR and feature not in FOLDER:
                evidence += f"; {using:,} of {files(total, kind)} also have this"
            yield self.finding(broken.level, feature, self.said(feature, value, n), evidence,
                               broken.advice or self.rule_advice(broken.allowed), "your rule",
                               value)  # fmt: skip

    @staticmethod
    def rule_advice(allowed: tuple[str, ...] | None) -> str:
        if allowed is None:
            return "Change it"
        return f"Use {' or '.join(allowed)}" if allowed else "Remove it"

    def by_baseline(self, feature: str) -> Iterator[Finding]:
        kind = self.facts.kind
        norm = self.baseline.norm(kind, feature)
        if norm is None:
            return  # this Drive has no single habit here
        usual, share = norm
        rules = self.rules.find(kind, self.facts.path, feature)
        if any(r.breaks(usual) for r in rules):
            return  # the common habit is the wrong one, so it is no measure for the rest
        total = files(self.baseline.total(kind, feature), kind)
        rare = self.rules.settings.rare_share
        for value, n in self.facts.counts[feature].most_common():
            if any(r.breaks(value) for r in rules):
                continue  # already reported
            learned = learned_value(feature, value)
            if feature in PRESENCE:
                having = 1 - share
                if having <= rare:
                    evidence = f"{percent(share)} of your other {total} have none"
                    yield self.finding("review", feature, self.said(feature, value, n), evidence,
                                       "Remove or fix it, unless it is deliberate", "baseline",
                                       value)  # fmt: skip
                continue
            used = self.baseline.share_using(kind, feature, learned)
            if learned != usual and used <= rare:
                evidence = (
                    f"{percent(share)} of your other {total} mainly use {usual}; "
                    f"{percent(used)} use {learned}"
                )
                yield self.finding("review", feature, self.said(feature, value, n), evidence,
                                   f"Use {usual}, unless this is deliberate", "baseline",
                                   value)  # fmt: skip

    def name_style(self) -> Iterator[Finding]:
        norm = self.baseline.folder_norm(self.facts.folder) if self.facts.in_drive else None
        (style,) = self.facts.counts["name style"]
        if norm and norm[0] != style:
            usual, n, total = norm
            evidence = f"{n:,} of the {total:,} other files in this folder are named '{usual}'"
            yield self.finding("review", "name style", style, evidence,
                               f"Rename it to match '{usual}'", "baseline", style)  # fmt: skip

    def place(self) -> Iterator[Finding]:
        f = self.facts
        here = (f.folder or "the top of the Drive") if f.in_drive else "not in your Drive yet"
        wanted = [p.folder for p in self.rules.places if fnmatchcase(f.name, p.name)]
        if wanted:
            if not (f.in_drive and any(fnmatchcase(f.folder, folder) for folder in wanted)):
                yield self.finding("fix", "location", here, "Your rule",
                                   f"Put it in {' or '.join(wanted)}", "your rule")  # fmt: skip
            return
        if self.rules.exempt(f.path, "name style"):
            return
        home = self.baseline.home_of(f.category) if f.category else None
        if home and (home[0] != f.folder or not f.in_drive):
            folder, n, total = home
            where = folder or "the top of the Drive"
            evidence = f"{n:,} of your {total:,} other '{f.category}: …' files are in {where}"
            yield self.finding("review", "location", here, evidence, f"Put it in {where}",
                               "baseline")  # fmt: skip
        elif f.in_drive and not f.folder and len(self.baseline) >= self.rules.settings.min_files:
            loose = self.baseline.folders[""]
            total = sum(self.baseline.folders.values())
            if total and loose / total <= self.rules.settings.rare_share:
                evidence = f"{total - loose:,} of your {total:,} other files are in a folder"
                yield self.finding("review", "location", here, evidence, "Move it to a folder",
                                   "baseline")  # fmt: skip


def compare(facts: FileFacts, baseline: Baseline, *, thin: bool = True) -> list[Finding]:
    """``thin=False`` leaves out "not enough to judge", which would repeat for every file."""
    with baseline.without(facts.file_id):
        found = [
            f for f in _File(facts, baseline).all() if thin or f.feature != "not enough to judge"
        ]
    return sorted(found, key=lambda f: LEVELS.index(f.level))


def duplicate_names(targets: Iterable[FileFacts]) -> list[Finding]:
    """Files of one kind with the same name in the same folder."""
    groups: defaultdict[tuple[str, str], list[FileFacts]] = defaultdict(list)
    for f in targets:
        groups[f.path.casefold(), f.kind].append(f)
    return [
        Finding(f.name, f.folder, "review", "duplicate name", f"{len(group)} files",
                "They have the same name and folder", "Rename or remove the extra copies", "note",
                url=f.url)
        for group in groups.values() if len(group) > 1 for f in group
    ]  # fmt: skip
