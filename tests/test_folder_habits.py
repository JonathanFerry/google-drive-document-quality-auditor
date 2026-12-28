"""Which files a file is compared with: its folder, its type, or the whole Drive."""

from __future__ import annotations

import json

import pytest

from drivenorm import report
from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.compare import COMMON, FEW, NEARBY, judge
from drivenorm.facts import FileFacts
from drivenorm.rules import Rule, Rules
from drivenorm.store import status_of


def make(n, folder="", kind="doc", **counts):
    fmt = {"doc": "Google Doc", "sheet": "Google Sheet", "slide": "Google Slides"}[kind]
    folder = folder or f"F{n}"
    facts = FileFacts(f"id{n}", f"N{n}", kind, fmt, path=f"{folder}/N{n}")
    for feature, value in counts.items():
        facts.add(feature.replace("_", " "), value)
    return facts


def look_at(facts, files, rules=None):
    return judge(facts, Baseline(rules or Rules(), files))


def many(value, start, count, folder="", **more):
    return [make(start + n, folder, dash=value, **more) for n in range(count)]


def test_a_folder_with_a_habit_of_its_own_is_measured_by_it():
    files = many("hyphen", 0, 30) + many("en dash", 100, 8, "Tour")
    assert look_at(make(999, "Tour", dash="en dash"), files).findings == []
    [found] = look_at(make(999, "Tour", dash="em dash"), files).findings
    assert found.evidence == (
        "8 of the 8 other Google Docs in this folder mainly use en dash; none use em dash"
    )
    assert found.wanted == ("en dash",) and found.level == "review" and found.basis == "baseline"


def test_what_the_rest_of_the_drive_does_is_not_reported_in_such_a_folder():
    """Whether the folder or the file is wrong, nobody can tell from here."""
    files = many("hyphen", 0, 30) + many("en dash", 100, 8, "Tour")
    verdict = look_at(make(999, "Tour", dash="hyphen"), files)
    assert verdict.findings == [] and [g.why for g in verdict.gaps] == [COMMON]


def test_a_value_that_is_too_common_in_the_drive_can_be_rare_in_its_folder():
    files = many("hyphen", 0, 20, "Tour") + many("em dash", 100, 8, "Menu")
    [found] = look_at(make(999, "Tour", dash="em dash"), files).findings
    assert "20 of the 20 other Google Docs in this folder" in found.evidence


@pytest.mark.parametrize(("same", "reported"), [(1, True), (2, False)])
def test_half_of_a_folder_is_no_exception(same, reported):
    files = many("hyphen", 0, 40) + many("em dash", 100, same, "Tour")
    files += many("hyphen", 200, 2, "Tour")
    verdict = look_at(make(999, "Tour", dash="em dash"), files)
    assert bool(verdict.findings) == reported
    assert [g.why for g in verdict.gaps] == ([] if reported else [NEARBY])


def test_a_file_never_speaks_for_itself():
    """Not in its folder, not in its type, not in the Drive."""
    odd = make(999, "Tour", dash="em dash")
    four = many("hyphen", 0, 4, "Tour")
    verdict = look_at(odd, [*four, odd])
    assert verdict.findings == [] and [g.why for g in verdict.gaps] == [FEW]
    [found] = look_at(odd, [*four, make(5, "Tour", dash="hyphen"), odd]).findings
    assert "5 of 5" in found.evidence or "5 of the 5" in found.evidence


SHEETS = [make(500 + n, kind="sheet", dash="hyphen") for n in range(2)]


def test_too_few_files_of_a_type_are_helped_by_the_whole_drive():
    odd = make(999, kind="sheet", dash="em dash")
    [found] = look_at(odd, many("hyphen", 0, 20) + SHEETS).findings
    assert found.evidence.startswith("22 of 22 comparable Google files of all types (100%)")


@pytest.mark.parametrize("sheets", [
    SHEETS[:1],  # one file shows nothing
    [make(500 + n, kind="sheet", dash="en dash") for n in range(2)],  # sheets are different
])  # fmt: skip
def test_but_only_if_those_few_do_the_same(sheets):
    odd = make(999, kind="sheet", dash="em dash")
    verdict = look_at(odd, many("hyphen", 0, 20) + sheets)
    assert verdict.findings == [] and [g.why for g in verdict.gaps] == [FEW]


def test_and_only_if_the_drive_has_a_clear_habit():
    odd = make(999, kind="sheet", dash="em dash")
    mixed = many("hyphen", 0, 14) + many("en dash", 100, 6)
    assert look_at(odd, mixed + SHEETS).findings == []


def test_what_a_type_cannot_have_is_not_counted_for_the_whole_drive():
    """Documents have no error cells, so they say nothing about them."""
    odd = make(999, kind="sheet", error_cell="#REF!")
    verdict = look_at(odd, many("hyphen", 0, 20) + SHEETS)
    assert verdict.findings == [] and [g.why for g in verdict.gaps] == [FEW]


def test_a_rule_still_comes_before_every_habit():
    files = many("hyphen", 0, 30) + many("en dash", 100, 8, "Tour")
    rules = Rules([Rule("dash", allowed=("em dash",))])
    assert look_at(make(999, "Tour", dash="em dash"), files, rules).findings == []
    [found] = look_at(make(999, "Tour", dash="en dash"), files, rules).findings
    assert found.basis == "your rule"
    never = Rules([Rule("dash", forbidden=("en dash",))])
    assert look_at(make(999, "Tour", dash="em dash"), files, never).findings == []


# --- weaker signs ---


FILES = [*many("hyphen", 0, 34), *many("em dash", 100, 5)]


def test_a_weaker_sign_is_no_finding():
    verdict = look_at(FILES[-1], FILES)  # 4 of the 38 others, a little over a tenth
    assert verdict.findings == [] and [h.feature for h in verdict.hints] == ["dash"]
    assert [g.why for g in verdict.gaps] == [COMMON]
    assert look_at(make(999, dash="em dash"), FILES + many("em dash", 200, 9)).hints == []


def test_weaker_signs_are_listed_apart_and_only_if_asked_for():
    def audit(**more):
        return run_audit("x", [status_of(f) for f in FILES], Baseline(Rules(), FILES), None,
                         max_rows=5, **more)  # fmt: skip

    plain, asked = audit(), audit(hints=True)
    assert plain.hints == [] and "hints" not in json.loads(plain.to_json())
    assert report.hints_text(plain) == "No weaker signs"
    assert len(json.loads(asked.to_json())["hints"]) == 5
    assert asked.findings == plain.findings == []
    assert report.summary(asked).splitlines()[0] == report.summary(plain).splitlines()[0]
    said = report.hints_text(asked)
    assert "These are not findings" in said and "[hint] dash" in said and "[review]" not in said
    assert "hint" not in json.dumps(report.tables(asked))
