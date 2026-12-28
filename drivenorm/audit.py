"""One audit: what was checked, against what, with which result.

Every report is a view of this record, so all of them say the same. Its ID is made
from its contents: the same files, baseline and rules give the same report ID.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import drivenorm
from drivenorm.baseline import Baseline
from drivenorm.compare import (
    COMMON,
    COMPLIES,
    DIFFERS,
    EXEMPT,
    IN_PART,
    NEARBY,
    NOT_CHECKED,
    NOTE,
    SPLIT,
    THIN,
    UNUSUAL_FONT,
    Finding,
    Gap,
    duplicate_names,
    judge,
    not_judged,
)
from drivenorm.features import CHECKS, PRESENCE
from drivenorm.rules import ID, Rules
from drivenorm.store import (
    COMPLETE,
    FACTS_VERSION,
    PARTIAL,
    STALE,
    UNREADABLE,
    BaselineInfo,
    FileStatus,
    now,
)

STATUSES = {
    COMPLETE: "read in full and checked",
    PARTIAL: "read in part and checked; what was not read is listed",
    STALE: "changed since it was last read and could not be read again, so not checked",
    UNREADABLE: "could not be read, so not checked",
    EXEMPT: "left out by your rules",
}
REPORT_SCHEMA = "drivenorm-report/2"
LIMITS = (
    "'to fix' breaks a rule you gave. 'to review' is unusual in your files, which does not "
    "make it wrong.",
    "A file without findings has nothing unusual among the checked features. That does not "
    "show that it is free of errors.",
)


@dataclass(frozen=True)
class Coverage:
    """How far one file was checked: in a word, and check by check."""

    file_id: str
    name: str
    folder: str
    status: str
    checks: dict[str, str]
    url: str = ""


def _how_far(status: str, checks: Mapping[str, str]) -> str:
    if status == EXEMPT:
        return EXEMPT
    if status in (STALE, UNREADABLE):
        return f"{NOT_CHECKED}: {status}"
    if status == PARTIAL:
        return IN_PART
    results = set(checks.values())
    if DIFFERS in results:
        return "fully checked, with differences"
    if results & {THIN, SPLIT}:
        return "read in full, some checks could not be judged"
    return "fully checked, no differences"


@dataclass
class Audit:
    scope: str
    files: list[FileStatus]
    findings: list[Finding]
    baseline: BaselineInfo | None
    rules: str  # fingerprint of the ruleset
    rule_count: int
    settings: dict[str, float]
    max_rows: int
    unjudged: dict[str, list[str]] = field(default_factory=dict)
    common: dict[str, list[str]] = field(default_factory=dict)
    gaps: dict[str, list[Gap]] = field(default_factory=dict)  # by file ID
    idle: list[str] = field(default_factory=list)  # paths and names in rules that fit no file
    unsupported: dict[str, int] = field(default_factory=dict)  # other types of file
    coverage: list[Coverage] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)  # rules that fit folders of one name
    # Weaker signs, in a list of their own. They are no findings and count as none.
    hints: list[Finding] = field(default_factory=list)
    created: str = field(default_factory=now)

    @property
    def statuses(self) -> dict[str, int]:
        counts = Counter(f.status for f in self.files)
        return {s: counts[s] for s in STATUSES if counts[s]}

    @property
    def checked(self) -> int:
        return sum(f.status in (COMPLETE, PARTIAL) for f in self.files)

    @property
    def missed(self) -> int:
        """Files that should have been checked and were not."""
        return sum(f.status in (STALE, UNREADABLE) for f in self.files)

    @property
    def complete(self) -> bool:
        """Was every file checked, at least in part? A run can finish without that."""
        return not self.missed

    @property
    def read_in_full(self) -> bool:
        return not self.missed and PARTIAL not in self.statuses

    @property
    def result(self) -> str:
        """The outcome in one line, which never calls "not checked" clean."""
        n = self.checked
        if not n:
            return "no file could be checked" if self.missed else "no file was checked"
        flagged = len({f.file_id for f in self.findings if f.level != "info"})
        files = f"{n:,} file{'' if n == 1 else 's'} checked"
        said = f"differences in {flagged:,} of {files}" if flagged else (
            f"no differences found in {files}")  # fmt: skip
        return said + (f"; {self.missed:,} could not be checked" if self.missed else "")

    @property
    def report_id(self) -> str:
        data = self._data()
        for item in data["files"]:
            del item["scanned_at"]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]

    def _data(self) -> dict[str, Any]:
        """Everything but the time and the ID, in a fixed order."""
        return {
            "schema": REPORT_SCHEMA,
            "drivenorm_version": drivenorm.__version__,
            "extraction_version": FACTS_VERSION,
            "scope": self.scope,
            "run_finished": True,  # a run that stops early writes no report
            "result": self.result,
            "every_file_checked": self.complete,
            "all_files_read_in_full": self.read_in_full,
            "baseline": self.baseline.__dict__ if self.baseline else None,
            "ruleset": {"id": self.rules, "rules": self.rule_count, "settings": self.settings,
                        "fit_no_file": self.idle, "fit_more_folders": self.ambiguous},
            "max_rows": self.max_rows,
            "coverage": {
                "statuses": self.statuses,
                "unsupported": self.unsupported,
                "files": [c.__dict__ for c in self.coverage],
            },
            "not_judged": self.unjudged,
            "too_common_to_report": self.common,
            "limits": list(LIMITS),
            "files": [
                {k: v for k, v in f.__dict__.items() if k != "facts"}
                | {"not_judged": [str(g) for g in self.gaps.get(f.file_id, [])]}
                for f in self.files
            ],
            "findings": [{"finding_id": f.finding_id, **f.__dict__} for f in self.findings],
        } | ({"hints": [f.__dict__ for f in self.hints]} if self.hints else {})  # fmt: skip

    def to_json(self) -> str:
        head = {"report_id": self.report_id, "created": self.created}
        return json.dumps(head | self._data(), ensure_ascii=False, indent=1) + "\n"


def run_audit(
    scope: str,
    files: Sequence[FileStatus],
    baseline: Baseline,
    info: BaselineInfo | None,
    *,
    max_rows: int,
    unsupported: Mapping[str, int] | None = None,
    duplicates: bool = False,
    whole: bool = False,
    hints: bool = False,
) -> Audit:
    rules = baseline.rules
    files = [
        replace(f, status=EXEMPT, detail="", facts=None) if rules.exempt(f.path, ids=f.ids) else f
        for f in files
    ]
    files.sort(key=lambda f: (f.path, f.file_id))
    readable = [f.facts for f in files if f.facts]
    findings: list[Finding] = []
    unjudged: defaultdict[str, set[str]] = defaultdict(set)
    common: defaultdict[str, set[str]] = defaultdict(set)
    gaps: dict[str, list[Gap]] = {}
    checks: dict[str, dict[str, str]] = {}
    weak: list[Finding] = []
    for facts in readable:
        verdict = judge(facts, baseline)
        findings += verdict.findings
        weak += verdict.hints if hints else []
        gaps[facts.file_id], checks[facts.file_id] = verdict.gaps, verdict.checks
        if len(files) == 1:  # otherwise it is said once for all files
            findings += not_judged(facts, verdict.gaps)
        for gap in verdict.gaps:
            if gap.why in (COMMON, NEARBY):
                common[facts.kind].add(_with_numbers(gap, facts.kind, baseline))
            else:
                unjudged[facts.kind].add(gap.track)
    if duplicates:
        twins = duplicate_names(readable, rules)
        findings += twins
        ids = {f.file_id for f in twins}
        for facts in readable:
            mine = checks[facts.file_id]
            if mine["duplicate name"] == NOT_CHECKED:
                mine["duplicate name"] = DIFFERS if facts.file_id in ids else COMPLIES
    for f in files:
        if f.status in (STALE, UNREADABLE):
            folder = f.path.removesuffix(f.name).rstrip("/")
            findings.append(
                Finding(f.name, folder, "info", "not checked", f"{f.status}: {f.detail}",
                        STATUSES[f.status].capitalize(), "Open it yourself, or run this again",
                        NOTE, url=f.url, file_id=f.file_id, modified=f.modified,
                        value=f.status)
            )  # fmt: skip
    coverage = []
    for f in files:
        none = EXEMPT if f.status == EXEMPT else NOT_CHECKED
        done = checks.get(f.file_id) or dict.fromkeys(CHECKS, none)
        folder = f.path.removesuffix(f.name).rstrip("/")
        coverage.append(Coverage(f.file_id, f.name, folder, _how_far(f.status, done), done, f.url))
    order = {f.file_id: n for n, f in enumerate(files)}
    # Files with a font you hardly have come first. This keeps the order within a file.
    unusual = {f.file_id for f in findings if UNUSUAL_FONT in f.evidence}
    findings.sort(key=lambda f: (f.file_id not in unusual, order[f.file_id]))
    return Audit(
        scope, files, findings, info, rules.fingerprint,
        len(rules.rules) + len(rules.places) + len(rules.exemptions),
        dict(rules.settings.__dict__), max_rows,
        {k: sorted(v) for k, v in sorted(unjudged.items())},
        {k: sorted(v) for k, v in sorted(common.items())}, gaps,
        rules.without_files([(f.path, f.name, f.ids) for f in files]) if whole else [],
        dict(unsupported or {}), coverage, _same_name(rules, files), weak,
    )  # fmt: skip


def _same_name(rules: Rules, files: Sequence[FileStatus]) -> list[str]:
    """Rules with a path that is more than one folder. They hold for all of them, which may
    not be what the person meant."""
    folders: defaultdict[str, set[str]] = defaultdict(set)
    for f in files:
        names = f.path.removesuffix(f.name).rstrip("/").split("/")
        # The last ID is the top of the Drive. With a "/" in a name the parts cannot be told.
        if names != [""] and len(names) == len(f.folder_ids) - 1:
            for n, fid in enumerate(reversed(f.folder_ids[:-1]), 1):
                folders["/".join(names[:n])].add(fid)
    return [
        f"'{p}' is {len(folders[p])} folders of one name, and the rule holds for all of them. To "
        f"mean one, use its ID as the path: {' or '.join(ID + i for i in sorted(folders[p]))}"
        for p in rules.paths if len(folders.get(p, ())) > 1
    ]  # fmt: skip


def _with_numbers(gap: Gap, kind: str, baseline: Baseline) -> str:
    if gap.track == "location":
        n, total = baseline.loose, baseline.folders.total()
    else:
        total = baseline.total(kind, gap.track)
        having = baseline.files_with[kind, gap.track]
        n = having if gap.track in PRESENCE else baseline.using(kind, gap.track, gap.value)
    return f"{gap.label} ({n:,} of {total:,} files)"
