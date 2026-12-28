"""The counting: who is in a share, where the borders are, and what the words claim."""

from __future__ import annotations

import json
import random

import pytest

from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.compare import compare
from drivenorm.facts import FileFacts
from drivenorm.rules import Exemption, Place, Rule, Rules, Settings
from drivenorm.store import FileStatus, status_of


def make(n, folder="T", kind="doc", fmt="Google Doc", notes=(), name=None, **counts):
    name = name or f"F{n}"
    path = f"{folder}/{name}" if folder else name
    facts = FileFacts(f"id{n}", name, kind, fmt, path=path, notes=list(notes))
    for feature, value in counts.items():
        facts.add(feature.replace("_", " "), value)
    return facts


def flagged(facts, files, rules=None):
    found = compare(facts, Baseline(rules or Rules(), files))
    return {f.feature: f for f in found if f.level != "info"}


NEW = make(999, dash="em dash")


@pytest.mark.parametrize(("count", "judged"), [(9, False), (10, True)])
def test_a_norm_needs_ten_files(count, judged):
    files = [make(n, folder=f"T{n}", dash="hyphen" if n else "en dash") for n in range(count)]
    assert ("dash" in flagged(NEW, files)) == judged


@pytest.mark.parametrize(("count", "judged"), [(4, False), (5, True)])
def test_five_files_are_enough_if_all_of_them_agree(count, judged):
    files = [make(n, folder=f"T{n}", dash="hyphen") for n in range(count)]
    assert ("dash" in flagged(NEW, files)) == judged
    strict = Rules(settings=Settings(min_folder_files=10))
    assert "dash" not in flagged(NEW, files, strict)


@pytest.mark.parametrize(("main", "norm"), [(59, False), (60, True)])
def test_a_norm_needs_sixty_percent(main, norm):
    others = ["en dash", "minus sign", "horizontal bar", "figure dash", "x", "y", "z", "w"]
    files = [make(n, dash="hyphen" if n < main else others[n % 8]) for n in range(100)]
    assert ("dash" in flagged(NEW, files)) == norm


@pytest.mark.parametrize(("users", "rare"), [(10, True), (11, False)])
def test_unusual_means_ten_percent_or_less(users, rare):
    files = [make(n, dash="em dash" if n < users else "hyphen") for n in range(100)]
    assert ("dash" in flagged(NEW, files)) == rare


@pytest.mark.parametrize(("having", "rare"), [(2, True), (3, False)])
def test_the_same_border_for_things_a_file_should_not_have(having, rare):
    files = [make(n, **({"placeholder": "[TBD]"} if n < having else {})) for n in range(20)]
    assert ("placeholder" in flagged(make(99, placeholder="[TBD]"), files)) == rare


@pytest.mark.parametrize(("style", "clear"), [(7, False), (8, True)])
def test_a_folder_style_needs_eighty_percent(style, clear):
    files = [
        make(n, **{"name style": "Title #1" if n < style else f"other {n}"}) for n in range(10)
    ]
    odd = make(99, **{"name style": "Title"})
    assert ("name style" in flagged(odd, files)) == clear
    loose = Rules(settings=Settings(folder_share=0.7))
    assert "name style" in flagged(odd, files, loose)


def test_leaving_a_file_out_moves_it_across_the_border():
    """Ten files with the feature are nine others for each of them: too few."""
    files = [make(n, folder=f"T{n}", dash="hyphen" if n else "en dash") for n in range(9)]
    files.append(NEW)
    assert flagged(NEW, files) == {}


def test_a_file_read_in_part_is_no_evidence_that_something_is_missing():
    files = [make(n, notes=["half"] if n < 8 else ()) for n in range(20)]
    why = flagged(make(99, placeholder="[TBD]"), files)["placeholder"].evidence
    assert why.startswith("12 of 12 comparable")
    # What was seen in such a file does count for habits.
    files = [make(n, notes=["half"], dash="hyphen") for n in range(10)]
    assert "dash" in flagged(NEW, files)
    # Names are always read in full.
    files = [make(n, notes=["half"]) for n in range(20)]
    assert "name marker" in flagged(make(99, **{"name marker": "Copy of"}), files)


def test_exempt_files_leave_every_count():
    rules = Rules(exemptions=[Exemption("Old/*")])
    old = [make(n, folder="Old", name=f"Bill: {n}", dash="em dash") for n in range(50)]
    files = [make(100 + n, dash="hyphen") for n in range(12)]
    baseline = Baseline(rules, old + files)
    assert len(baseline) == 12 and baseline.formats["Google Doc"] == 12
    assert baseline.folders["Old"] == 0 and not baseline.home_of("Bill")
    assert "12 of 12" in flagged(NEW, old + files, rules)["dash"].evidence


def test_an_exemption_of_one_check_leaves_only_that_count():
    rules = Rules(exemptions=[Exemption("Old/*", ("dash",))])
    old = [make(n, folder="Old", dash="em dash", font="Lora") for n in range(20)]
    baseline = Baseline(rules, old)
    assert baseline.total("doc", "dash") == 0 and baseline.total("doc", "font") == 20


def test_only_a_rule_can_say_fix():
    rules = Rules([Rule("font", forbidden=("Arial",))], [Place("Bill: *", "Bills")])
    files = [make(n, dash="hyphen", font="Lora") for n in range(20)]
    odd = make(99, folder="", name="Bill: May", dash="em dash", font="Arial", placeholder="[TBD]")
    found = flagged(odd, files, rules)
    assert {k: (f.level, f.basis) for k, f in found.items()} == {
        "font": ("fix", "your rule"),
        "location": ("fix", "your rule"),
        "dash": ("review", "baseline"),
        "placeholder": ("review", "baseline"),
    }
    assert "unless" in found["dash"].advice and "unless" in found["placeholder"].advice


def test_a_file_that_is_both_a_place_and_exempt_from_places():
    rules = Rules([], [Place("Bill: *", "Bills")], [Exemption("T/*", ("location",))])
    assert flagged(make(1, name="Bill: May"), [], rules) == {}


def test_evidence_grammar():
    files = [make(n, dash="hyphen") for n in range(20)]
    assert flagged(NEW, files)["dash"].evidence.endswith("; none use em dash")
    files.append(make(20, dash="em dash"))
    assert flagged(NEW, files)["dash"].evidence.endswith("; 1 uses em dash")
    files.append(make(21, dash="em dash"))
    assert flagged(NEW, files)["dash"].evidence.endswith("; 2 use em dash")


# --- the record of an audit ----------------------------------------------------------


def audit(files, extra=(), rules=None):
    base = Baseline(rules or Rules(), files)
    statuses = [status_of(f) for f in files] + list(extra)
    return run_audit("all", statuses, base, None, max_rows=9, duplicates=True)


def test_the_order_of_files_changes_nothing():
    files = [make(n, dash="hyphen" if n else "em dash", font="Lora") for n in range(30)]
    first = audit(files)
    shuffled = files[:]
    random.Random(1).shuffle(shuffled)
    second = audit(shuffled)
    assert first.report_id == second.report_id
    assert [f.finding_id for f in first.findings] == [f.finding_id for f in second.findings]


def test_a_finding_keeps_its_id_while_the_rest_of_the_drive_changes():
    odd = make(99, dash="em dash")
    files = [make(n, dash="hyphen") for n in range(20)]
    before = flagged(odd, files)["dash"]
    after = flagged(odd, [*files, make(50, dash="hyphen")])["dash"]
    assert before.evidence != after.evidence and before.finding_id == after.finding_id
    assert before.finding_id != flagged(make(98, dash="em dash"), files)["dash"].finding_id


def test_ids_within_a_report_are_unique():
    files = [make(n, dash="hyphen", font="Lora") for n in range(20)]
    files += [make(n, name="Same", dash="em dash", font="Arial") for n in (70, 71)]
    ids = [f.finding_id for f in audit(files).findings]
    assert len(ids) == len(set(ids)) > 4


def test_the_record_is_complete_and_can_be_read_by_a_program():
    files = [make(n, dash="hyphen") for n in range(12)]
    files[3].notes.append("Tab 'A': only the first 9 of 20 rows were read")
    gone = FileStatus("gone", "G", "T/G", "Google Doc", "stale", "Google answered 404", "2026")
    exempt = make(77, folder="Old", dash="em dash")
    rules = Rules(exemptions=[Exemption("Old/*")])
    record = audit([*files, exempt], [gone], rules)
    data = json.loads(record.to_json())
    assert data["every_file_checked"] is False
    assert data["coverage"]["statuses"] == {"complete": 11, "partial": 1, "stale": 1, "exempt": 1}
    assert data["coverage"]["unsupported"] == {} and len(data["coverage"]["files"]) == 14
    assert data["ruleset"]["id"] == rules.fingerprint
    assert data["not_judged"] == {}
    (missed,) = [f for f in data["findings"] if f["feature"] == "not checked"]
    assert missed["file_id"] == "gone" and "404" in missed["found"]
    assert not [f for f in data["findings"] if f["file_id"] == "id77"]
    assert {"report_id", "created", "extraction_version", "baseline", "limits"} <= data.keys()


def test_the_fingerprint_follows_the_meaning_of_the_rules():
    one = Rules([Rule("font", allowed=("Lora",))])
    assert one.fingerprint == Rules([Rule("font", allowed=("Lora",))]).fingerprint
    others = [
        Rules(),
        Rules([Rule("font", allowed=("Arial",))]),
        Rules(one.rules, settings=Settings(min_files=11)),
        Rules(one.rules, exemptions=[Exemption("a")]),
    ]
    assert len({r.fingerprint for r in [one, *others]}) == 5
