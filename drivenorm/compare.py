"""Compare a file with a person's rules, then with the baseline of their Drive.

Only a rule can make something "to fix". What the baseline finds is unusual, which
is not the same as wrong, so it is never more than "to review".
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from drivenorm.baseline import ANY, Baseline, Norm
from drivenorm.colors import nearest
from drivenorm.facts import FileFacts
from drivenorm.features import (
    CHECKS,
    COLOR,
    FOLDER,
    GOOGLE_ONLY,
    KINDS_WITH,
    NAME_CHECKS,
    PICKER,
    PRESENCE,
    RULE_ONLY,
    learned_value,
    tracks,
)
from drivenorm.rules import FONTS, ID, Rules, instead, matches
from drivenorm.text import PLAIN_NUMBER, bare_name

KIND_NAMES = {"doc": "Google Docs", "sheet": "Google Sheets", "slide": "Google Slides files"}
SINGULAR = {"doc": "Google Doc", "sheet": "Google Sheet", "slide": "Google Slides file"}
LEVELS = ("fix", "review", "info")
RULE, LEARNED, NOTE = "your rule", "baseline", "note"
# Why the baseline says nothing about something in a file.
FEW = "too few comparable files"
MIXED = "no clear habit"
COMMON = "too common to be unusual"
NEARBY = "others in its folder do the same"
AGAINST = "your rule forbids the usual value"
MISPLACED = "the file belongs in another folder"
ELSEWHERE = "its folder is not in your Drive"
UNUSUAL_FONT = "An unusual font for you"
YOURS = "only a rule of yours can say what it should be"
TOP = "the top of the Drive"
# What became of one check of one file.
COMPLIES = "complies"
DIFFERS = "differs"
SPLIT = "differs, but too common to report"
THIN = "not enough evidence"
IN_PART = "read in part"
NOTHING = "nothing to check"
NOT_THIS_TYPE = "not for this type"
NOT_CHECKED = "not checked"
EXEMPT = "exempt"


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
    # What it should be: one value, several to choose from, or none at all. None: not known.
    wanted: tuple[str, ...] | None = None
    anchor: str = ""  # the end of a link that opens the place, if Google has one

    @property
    def finding_id(self) -> str:
        """The same in every run, as long as the file still has the same deviation."""
        parts = (self.file_id or f"{self.folder}/{self.name}", self.feature, self.value, self.basis)
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Gap:
    """Something in a file that was not judged. Silence would look like "nothing wrong"."""

    track: str
    why: str
    value: str = ""

    @property
    def feature(self) -> str:
        return self.track.partition(",")[0]

    @property
    def label(self) -> str:
        return f"{self.track}: {self.value}" if self.value else self.track

    def __str__(self) -> str:
        return f"{self.label}: {self.why}"


@dataclass
class Verdict:
    findings: list[Finding] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    checks: dict[str, str] = field(default_factory=dict)  # what became of each check
    # Signs too weak for a finding. They are never counted, proposed or applied.
    hints: list[Finding] = field(default_factory=list)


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


def of_norm(norm: Norm, kind: str) -> str:
    """The same for a norm, which can be that of a folder or of the whole Drive."""
    if norm.group == ANY:
        return (
            f"{norm.files:,} of {norm.total:,} comparable Google files of all types "
            f"({percent(norm.files / norm.total)})"
        )
    if norm.group in ("", kind):
        return share(norm.files, norm.total, kind)
    return f"{norm.files:,} of the {norm.total:,} other {KIND_NAMES[kind]} in this folder"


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
        self.gaps: list[Gap] = []
        self.hints: list[Finding] = []
        self.counts = self._counts()
        self.at_home = False  # it is where its category, or a rule, wants it

    def _counts(self) -> dict[str, Counter[str]]:
        """What the file shows. The number of "Unit 1" belongs to the title, unless the rules
        for this very file name plain numbers as a way of numbering."""
        f, check = self.facts, "name numbering"
        rules = self.rules.find(f.kind, f.path, check, f.ids)
        named = any("1" in (*(r.allowed or ()), *r.forbidden) for r in rules)
        if check in f.counts or not named or not PLAIN_NUMBER.search(bare_name(f.name)):
            return f.counts
        return f.counts | {check: Counter({"1": 1})}

    def exempt(self, check: str) -> bool:
        return self.rules.exempt(self.facts.path, check, self.facts.ids)

    def finding(self, level: str, feature: str, found: str, evidence: str, advice: str,
                basis: str, value: str = "",
                wanted: tuple[str, ...] | None = None) -> Finding:  # fmt: skip
        f = self.facts
        where, snippet = f.examples.get(feature, {}).get(value, ("", ""))
        return Finding(f.name, f.folder, level, feature, found, evidence, advice, basis, where,
                       snippet, f.url, f.file_id, f.modified, value or found, wanted,
                       f.anchors.get(feature, {}).get(value, ""))  # fmt: skip

    def said(self, feature: str, value: str, n: int) -> str:
        return f"{value} ({amount(feature, self.facts.kind, n)})"

    def all(self) -> Iterator[Finding]:
        if not self.facts.is_google and not self.exempt("file format"):
            yield self.format()
        place = [] if self.exempt("location") else list(self.place())
        for feature, values in self.counts.items():
            if self.exempt(feature):
                continue
            rules = self.rules.find(self.facts.kind, self.facts.path, feature, self.facts.ids)
            if rules:
                yield from self.by_rule(feature)
            # "Only these" settles a feature. "Never these" leaves the other values open.
            if any(r.allowed is not None for r in rules):
                continue
            if feature in FOLDER:
                if place:  # the names of a folder it is not at home in say nothing
                    self.gaps.append(Gap(feature, MISPLACED))
                else:
                    yield from self.name_style()
                continue
            if feature in RULE_ONLY:
                self.gaps.append(Gap(feature, YOURS))
                continue
            for track, part in tracks(feature, values).items():
                yield from self.by_baseline(feature, track, part)
        yield from place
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
        total, settings = google + same, self.rules.settings
        convert = total >= settings.min_files and google / total >= settings.norm_share
        advice = f"Consider converting it to a {SINGULAR[f.kind]}" if convert else ""
        return self.finding("review" if convert else "info", "file format", f.format, evidence,
                            advice, LEARNED if convert else NOTE)  # fmt: skip

    def by_rule(self, feature: str) -> Iterator[Finding]:
        kind = self.facts.kind
        rules = self.rules.find(kind, self.facts.path, feature, self.facts.ids)
        found = []
        for value, n in _by_count(self.counts[feature]):
            broken = next((r for r in rules if r.breaks(value)), None)
            if not broken:
                continue
            wanted = instead(rules, value, self.facts.ids)
            evidence, rare = "Your rule", False
            if feature not in COLOR and feature not in FOLDER:
                (track,) = tracks(feature, {value: n})
                total = self.baseline.total(kind, track)
                using = self.baseline.using(kind, track, learned_value(feature, value))
                if total and (feature, value) != ("name numbering", "1"):  # never counted
                    evidence += f"; {share(using, total, kind)} also have this"
                    rare = feature in FONTS and self.baseline.is_rare(using, total)
                    evidence += f". {UNUSUAL_FONT}" if rare else ""
            f = self.finding(broken.level, feature, self.said(feature, value, n), evidence,
                             broken.advice or self.rule_advice(wanted), RULE,
                             value, wanted)  # fmt: skip
            found.append((not rare, f))
        # A font you hardly have comes before one that is all over your Drive.
        yield from (f for _, f in sorted(found, key=lambda pair: pair[0]))

    @staticmethod
    def rule_advice(allowed: tuple[str, ...] | None) -> str:
        if allowed is None:
            return "Change it"
        return f"Use {' or '.join(allowed)}" if allowed else "Remove it"

    def by_baseline(self, feature: str, track: str, values: Counter[str]) -> Iterator[Finding]:
        kind = self.facts.kind
        rules = self.rules.find(kind, self.facts.path, feature, self.facts.ids)
        if all(any(r.breaks(value) for r in rules) for value in values):
            return  # already reported
        folder, wide = self.baseline.usual(self.facts, track)
        # A folder with a habit of its own is measured by that.
        norm = folder if folder and (not wide or folder.value != wide.value) else wide
        if norm is None:
            self.gaps.append(self.no_norm(track, self.baseline.total(kind, track),
                                          self.rules.settings.min_files))  # fmt: skip
            return
        if any(r.breaks(n.value) for r in rules for n in (folder, wide) if n):
            self.gaps.append(Gap(track, AGAINST))  # so it is no measure for the rest
            return
        for value, n in _by_count(values):
            if any(r.breaks(value) for r in rules):
                continue  # already reported
            has = feature in PRESENCE
            learned = "" if has else learned_value(feature, value)
            if not has and learned == norm.value:
                continue
            if not has and wide and learned == wide.value:  # the folder differs, not the file
                self.gaps.append(Gap(track, COMMON, learned))
                continue
            if self.baseline.shared_nearby(self.facts, track, learned):
                self.gaps.append(Gap(track, NEARBY, learned))
                continue
            by = next((x for x in (norm, folder) if x and self._rare(x, track, learned)), None)
            if by:
                yield self.unusual(feature, value, n, learned, by, track)
                continue
            self.gaps.append(Gap(track, COMMON, learned))
            if self.baseline.is_uncommon(self.baseline.using(norm.group, track, learned),
                                         norm.total):  # fmt: skip
                self.hints.append(self.unusual(feature, value, n, learned, norm, track))

    def _rare(self, norm: Norm, track: str, learned: str) -> bool:
        return self.baseline.is_rare(self.baseline.using(norm.group, track, learned), norm.total)

    def unusual(self, feature: str, value: str, n: int, learned: str, norm: Norm,
                track: str) -> Finding:  # fmt: skip
        most = of_norm(norm, self.facts.kind)
        if feature in PRESENCE:
            return self.finding("review", feature, self.said(feature, value, n),
                                f"{most} have none", "Remove or fix it, unless it is deliberate",
                                LEARNED, value, ())  # fmt: skip
        used = self.baseline.using(norm.group, track, learned)
        others = "none use" if not used else "1 uses" if used == 1 else f"{used:,} use"
        wanted = nearest(value) if norm.value == PICKER else norm.value
        return self.finding("review", feature, self.said(feature, value, n),
                            f"{most} mainly use {norm.value}; {others} {learned}",
                            f"Use {norm.value}, unless this is deliberate", LEARNED,
                            value, (wanted,))  # fmt: skip

    @staticmethod
    def no_norm(track: str, total: int, needed: int) -> Gap:
        return Gap(track, FEW if total < needed else MIXED)

    def clear(self, track: str, norm: Norm | None, values: Counter[str]) -> Norm | None:
        """The habit of a folder or category. When there is none, that is a gap."""
        if norm is None:
            needed = self.rules.settings.min_folder_files
            self.gaps.append(self.no_norm(track, values.total(), needed))
        return norm

    def name_style(self) -> Iterator[Finding]:
        if not self.facts.placed:
            self.gaps.append(Gap("name style", ELSEWHERE))
            return
        folder = self.facts.home
        norm = self.clear("name style", self.baseline.folder_norm(folder),
                          self.baseline.folder_styles[folder])  # fmt: skip
        (style,) = self.facts.counts["name style"]
        if norm and norm.value != style:
            evidence = (
                f"{norm.files:,} of the {norm.total:,} other files in this folder are named "
                f"'{norm.value}'"
            )
            yield self.finding("review", "name style", style, evidence,
                               f"Rename it to match '{norm.value}', unless this is deliberate",
                               LEARNED, style, (norm.value,))  # fmt: skip

    def place(self) -> Iterator[Finding]:
        f = self.facts
        here = (f.folder or TOP) if f.in_drive else "not in your Drive yet"
        wanted = [p.folder for p in self.rules.places if matches(f.name, p.name)]
        if wanted:
            self.at_home = f.in_drive and any(_is_folder(f, folder) for folder in wanted)
            if not self.at_home:
                yield self.finding("fix", "location", here, "Your rule",
                                   f"Put it in {' or '.join(map(self._folder, wanted))}", RULE,
                                   wanted=tuple(wanted))  # fmt: skip
            return
        if f.in_drive and not f.placed:
            self.gaps.append(Gap("location", ELSEWHERE))
            return
        home = None
        if f.category:
            home = self.clear("location", self.baseline.home_of(f.category),
                              self.baseline.category_folders[f.category])  # fmt: skip
        self.at_home = bool(home and home.value == f.home and f.in_drive)
        if home and not self.at_home:
            where = self.baseline.folder_name(home.value) or TOP
            evidence = (
                f"{home.files:,} of your {home.total:,} other '{f.category}: …' files are in "
                f"{where}"
            )
            yield self.finding("review", "location", here, evidence,
                               f"Consider putting it in {where}", LEARNED,
                               wanted=(home.value,))  # fmt: skip
        elif f.in_drive and not f.folder:
            loose = self.baseline.loose
            total = sum(self.baseline.folders.values())
            if total < self.rules.settings.min_files:
                self.gaps.append(Gap("location", FEW))
            elif not self.baseline.is_rare(loose, total):
                self.gaps.append(Gap("location", COMMON, TOP))
            else:
                evidence = f"{total - loose:,} of your {total:,} other files are in a folder"
                yield self.finding("review", "location", here, evidence,
                                   "Consider moving it to a folder", LEARNED)  # fmt: skip

    def _folder(self, wanted: str) -> str:
        """A folder that a rule names by its ID is said by its name, if that is known."""
        if not wanted.startswith(ID):
            return wanted
        return self.baseline.names.get(wanted.removeprefix(ID)) or "the folder that your rule names"

    def coverage(self, found: list[Finding]) -> Iterator[tuple[str, str]]:
        """What became of each check. "Nothing found" is only said of what was looked at."""
        f = self.facts
        differs = {x.feature for x in found if x.basis != NOTE}
        split = {g.feature for g in self.gaps if g.why in (COMMON, NEARBY)}
        open_ = {g.feature for g in self.gaps if g.why not in (COMMON, NEARBY)}
        for check in CHECKS:
            if f.kind not in KINDS_WITH.get(check, (f.kind,)) or (
                check in GOOGLE_ONLY and not f.is_google
            ):
                yield check, NOT_THIS_TYPE
            elif self.exempt(check):
                yield check, EXEMPT
            elif check in differs:
                yield check, DIFFERS
            elif check == "file format":
                yield check, COMPLIES if f.is_google else THIN
            elif check == "duplicate name":
                yield check, NOT_CHECKED  # one file cannot say. See run_audit
            elif check in split:
                yield check, SPLIT
            elif check in open_:
                yield check, THIN
            elif check == "location":
                yield check, COMPLIES if self.at_home else NOTHING
            elif f.partial and check not in NAME_CHECKS:
                yield check, IN_PART
            else:
                yield check, COMPLIES if check in self.counts or check in PRESENCE else NOTHING


def _is_folder(facts: FileFacts, wanted: str) -> bool:
    if wanted.startswith(ID):
        return wanted.removeprefix(ID) in facts.folder_ids[:1]
    return matches(facts.folder, wanted)


def _by_count(values: Counter[str]) -> list[tuple[str, int]]:
    """Most common first; ties in alphabetical order, so a report is the same every time."""
    return sorted(values.items(), key=lambda pair: (-pair[1], pair[0]))


def judge(facts: FileFacts, baseline: Baseline) -> Verdict:
    if baseline.rules.exempt(facts.path, ids=facts.ids):
        return Verdict(checks=dict.fromkeys(CHECKS, EXEMPT))
    baseline.rules.refuse_if_stuck(facts.kind, facts.path, facts.ids)
    with baseline.without(facts.file_id):
        file = _File(facts, baseline)
        found = sorted(file.all(), key=lambda f: LEVELS.index(f.level))
    return Verdict(found, sorted(set(file.gaps), key=str), dict(file.coverage(found)), file.hints)


def not_judged(facts: FileFacts, gaps: Iterable[Gap]) -> list[Finding]:
    """The gaps of one file as notes, one for each reason."""
    by_reason: defaultdict[str, list[str]] = defaultdict(list)
    for gap in gaps:
        by_reason[gap.why].append(gap.label)
    return [
        Finding(facts.name, facts.folder, "info", "not judged", ", ".join(labels),
                why[0].upper() + why[1:], "", NOTE, url=facts.url, file_id=facts.file_id,
                modified=facts.modified, value=why)
        for why, labels in sorted(by_reason.items())
    ]  # fmt: skip


def compare(facts: FileFacts, baseline: Baseline) -> list[Finding]:
    """The findings of one file, with what was not judged."""
    verdict = judge(facts, baseline)
    return verdict.findings + not_judged(facts, verdict.gaps)


def duplicate_names(targets: Iterable[FileFacts], rules: Rules) -> list[Finding]:
    """Files of one kind with the same name in the same folder of the Drive."""
    groups: defaultdict[tuple[str, str, str], list[FileFacts]] = defaultdict(list)
    for f in targets:
        exempt = rules.exempt(f.path, "duplicate name", f.ids)
        if f.placed and not exempt:
            groups[f.home, f.name.casefold(), f.kind].append(f)
    return [
        Finding(f.name, f.folder, "review", "duplicate name", f"{len(group)} files",
                "They have the same name and folder", "Check whether each one is needed", NOTE,
                url=f.url, file_id=f.file_id, modified=f.modified, value="duplicate")
        for group in groups.values() if len(group) > 1 for f in group
    ]  # fmt: skip
