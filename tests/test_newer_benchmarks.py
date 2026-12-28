"""The benchmarks that came with folder habits: the mixed Drives and the newer rules."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from benchmark import mixed_corpus, mixed_run, new_rules
from benchmark.run import RESULTS, fingerprint
from drivenorm.features import CHECKS

ROOT = Path(__file__).parent.parent


@pytest.mark.timeout(300)
@pytest.mark.parametrize("module", [mixed_run, new_rules])
def test_development_results_are_the_saved_ones(module, capsys):
    assert module.main(["--check"]) == 0
    assert "The same as" in capsys.readouterr().out


def test_the_two_mixed_sets_share_no_words():
    one, other = mixed_corpus.WORDS["mixed-development"], mixed_corpus.WORDS["mixed-holdout"]
    for part in one:
        assert not set(one[part]) & set(other[part]) - {11}, part


def test_the_mixed_drives_have_every_hard_case():
    files = [f for d in mixed_run.drives("mixed-development") for f in d.files]
    looks = Counter(look for f in files for look in f.planted.values())
    assert {"a common mistake", "beyond the row limit", "against a rule"} <= set(looks)
    reasons = {reason for f in files for reason in f.exceptions.values()}
    assert set(mixed_corpus.ON_PURPOSE.values()) <= reasons
    assert any(f.unread for f in files) and any(f.exempt for f in files)
    assert not any(set(f.planted) & set(f.exceptions) for f in files)


def test_the_newer_rules_are_all_in_it():
    drives = new_rules.drives("new-development")
    assert {c for d in drives for f in d.files for c in f.cases} == set(new_rules.RULES)
    assert set(new_rules.RULES) <= set(CHECKS)


def test_a_comparison_needs_the_same_set():
    result = json.loads((RESULTS / "mixed-development.json").read_text("utf-8"))
    assert "recall: +0.0 points (+0.0 to +0.0)" in mixed_run.compare(result, result)
    with pytest.raises(SystemExit):
        mixed_run.compare(result, result | {"corpus": "another"})


def test_the_drives_are_the_same_every_time():
    one, other = (new_rules.build("new-development", "1", 2) for _ in range(2))
    assert fingerprint(one) == fingerprint(other)
