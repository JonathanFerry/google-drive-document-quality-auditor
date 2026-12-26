"""One audit: what was checked, against what, with which result.

Every report is a view of this record, so all of them say the same. Its ID is made
from its contents: the same files, baseline and rules give the same report ID.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import drivenorm
from drivenorm.baseline import Baseline
from drivenorm.compare import NOTE, THIN, Finding, compare, duplicate_names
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

EXEMPT = "exempt"
STATUSES = {
    COMPLETE: "read in full and checked",
    PARTIAL: "read in part and checked; what was not read is listed",
    STALE: "changed since it was last read and could not be read again, so not checked",
    UNREADABLE: "could not be read, so not checked",
    EXEMPT: "left out by your rules",
}
REPORT_SCHEMA = "drivenorm-report/1"
LIMITS = (
    "'to fix' breaks a rule you gave. 'to review' is unusual in your files, which does not "
    "make it wrong.",
    "A file without findings has nothing unusual among the checked features. That does not "
    "show that it is free of errors.",
)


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
    unsupported: int = 0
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
        return not self.missed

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
            "complete": self.complete,
            "baseline": self.baseline.__dict__ if self.baseline else None,
            "ruleset": {"id": self.rules, "rules": self.rule_count, "settings": self.settings},
            "max_rows": self.max_rows,
            "coverage": {**self.statuses, "unsupported type": self.unsupported},
            "not_judged": self.unjudged,
            "too_common_to_report": self.common,
            "limits": list(LIMITS),
            "files": [
                {k: v for k, v in f.__dict__.items() if k != "facts"} for f in self.files
            ],
            "findings": [{"finding_id": f.finding_id, **f.__dict__} for f in self.findings],
        }  # fmt: skip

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
    unsupported: int = 0,
    duplicates: bool = False,
) -> Audit:
    rules = baseline.rules
    files = [
        replace(f, status=EXEMPT, detail="", facts=None) if rules.exempt(f.path) else f
        for f in files
    ]
    files.sort(key=lambda f: (f.path, f.file_id))
    readable = [f.facts for f in files if f.facts]
    alone = len(files) == 1
    findings: list[Finding] = []
    unjudged = {} if alone else {k: set(v) for k, v in baseline.unjudged().items()}
    for facts in readable:
        for found in compare(facts, baseline):
            if found.feature == THIN and not alone:  # said once for all files
                unjudged.setdefault(facts.kind, set()).update(found.found.split(", "))
            else:
                findings.append(found)
    if duplicates:
        findings += duplicate_names(readable, rules)
    for f in files:
        if f.status in (STALE, UNREADABLE):
            folder = f.path.removesuffix(f.name).rstrip("/")
            findings.append(
                Finding(f.name, folder, "info", "not checked", f"{f.status}: {f.detail}",
                        STATUSES[f.status].capitalize(), "Open it yourself, or run this again",
                        NOTE, url=f.url, file_id=f.file_id, modified=f.modified,
                        value=f.status)
            )  # fmt: skip
    order = {f.file_id: n for n, f in enumerate(files)}
    findings.sort(key=lambda f: order[f.file_id])  # keeps the order within a file
    return Audit(
        scope, files, findings, info, rules.fingerprint,
        len(rules.rules) + len(rules.places) + len(rules.exemptions),
        dict(rules.settings.__dict__), max_rows,
        {k: sorted(v) for k, v in sorted(unjudged.items())},
        {} if alone else baseline.common(), unsupported,
    )  # fmt: skip
