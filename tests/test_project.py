"""The benchmark, the leak guard, and whether the documentation is still true."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

import drivenorm
from benchmark import corpus, rules_corpus, run
from benchmark.run import Unit
from drivenorm import cli, drive, readers, store
from drivenorm.features import CHECKS
from drivenorm.readers import local
from drivenorm.rules import Settings, load_rules
from drivenorm.wishes import understand
from scripts import leak_guard

ROOT = Path(__file__).parent.parent


def text(name):
    return (ROOT / name).read_text("utf-8")


# --- the benchmark ---


@pytest.mark.parametrize("name", ["corpus.py", "render.py", "rules_corpus.py"])
def test_the_answer_key_is_made_without_the_tool(name):
    imported = set()
    for node in ast.walk(ast.parse(text(f"benchmark/{name}"))):
        if isinstance(node, ast.Import):
            imported |= {a.name.partition(".")[0] for a in node.names}
        if isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").partition(".")[0])
    assert not imported & {"drivenorm", "tests"}


def test_the_held_out_set_is_the_one_that_was_locked():
    lock = json.loads(text("benchmark/holdout.lock.json"))
    assert run.fingerprint(corpus.build("holdout")) == lock["corpus"]
    assert json.loads(text("benchmark/results/holdout.json"))["corpus"] == lock["corpus"]


def test_the_two_sets_share_no_words_fonts_or_drives():
    one, other = corpus.WORDS["development"], corpus.WORDS["holdout"]
    for part in one:
        assert not set(one[part]) & set(other[part]) - {11}, part  # 11 points is everywhere
    ids = [{f.id for d in corpus.build(s) for f in d.files} for s in corpus.SETS]
    assert not ids[0] & ids[1]


def test_the_corpus_has_every_hard_case():
    for which in corpus.SETS:
        files = [f for d in corpus.build(which) for f in d.files]
        looks = Counter(look for f in files for look in f.planted.values())
        reasons = Counter(reason for f in files for reason in f.exceptions.values())
        assert {f.format for f in files} == set(corpus.FORMATS)
        assert min(looks.values()) > 0 and {"beyond the row limit", "against a rule"} <= set(looks)
        assert len(reasons) == 5, reasons
        assert any(f.unread for f in files)
        assert not any(set(f.planted) & set(f.exceptions) for f in files)


def test_development_results_are_the_published_ones(capsys):
    assert run.main(["--check"]) == 0
    assert "The same as development.json" in capsys.readouterr().out


def test_scoring_by_hand():
    def unit(deviation, flagged, drive_="A"):
        return Unit(drive_, 9, "Word", "dash", deviation, flagged, "baseline", "", "", False)

    units = [unit(True, True)] * 3 + [unit(True, False)] + [unit(False, True)] * 2
    units += [unit(False, False)] * 4
    rates = run.rates(units)
    assert (rates["tp"], rates["fn"], rates["fp"], rates["tn"]) == (3, 1, 2, 4)
    assert (rates["precision"], rates["recall"], rates["f1"]) == (0.6, 0.75, 0.6667)
    assert (rates["false positive rate"], rates["false negative rate"]) == (0.3333, 0.25)
    assert run.rates([unit(False, False)])["precision"] is None
    low, high = run.interval([*units, unit(True, True, "B")], "precision")
    assert (low, high) == (0.6, 1.0)


# --- the leak guard ---


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("GOCSPX-" + "a" * 28, "Google client secret"),
        ("ya29." + "a" * 30, "Google sign-in token"),
        ("/Users/" + "somebody/notes", "home folder"),
        ("somebody" + "@" + "mail.net", "email address"),
        ("https://docs.google.com/document/d/" + "a" * 30, "link to a Google file"),
        ("a Secret Plan", "private word"),
    ],
)
def test_the_leak_guard_finds(line, kind):
    assert leak_guard.problems("a.py", f"fine\n{line}\n".encode(), ["secret plan"]) == [(2, kind)]


def test_the_leak_guard_looks_inside_the_office_files():
    data = (ROOT / "tests/data/doc.docx").read_bytes()
    assert leak_guard.problems("tests/data/doc.docx", data, []) == []
    assert leak_guard.problems("tests/data/doc.docx", data, ["bring a map"])
    assert leak_guard.problems("other.bin", data, []) == [(0, "binary file")]
    assert leak_guard.NAMES.search("sub/report.csv") and leak_guard.NAMES.search("token-1.json")


# --- the documentation ---


def test_the_demo_shown_is_the_demo():
    """In a process of its own: a Windows console or another locale must not change it."""
    done = subprocess.run(
        [sys.executable, "-m", "drivenorm", "demo"], capture_output=True, check=True, cwd=ROOT
    )
    said = done.stdout.decode("utf-8").replace("\r\n", "\n")
    assert said == text("docs/demo.txt"), "run: drivenorm demo > docs/demo.txt"


def test_the_readme_quotes_the_demo():
    demo = text("docs/demo.txt")
    quoted = re.search(r"```text\n(.*?)```", text("README.md"), re.S)[1]
    for part in quoted.strip().split("\n...\n"):
        assert part in demo


def test_the_examples_work(capsys):
    rules = load_rules(ROOT / "examples/rules.toml")
    assert rules.rules and rules.places and rules.exemptions
    result = understand(text("examples/my-rules.txt"))
    assert result.rules.rules and not result.unknown


def test_every_check_and_setting_is_documented():
    method = text("docs/method.md")
    assert not [name for name in CHECKS if f"`{name}`" not in method]
    for name, value in Settings().__dict__.items():
        assert f"| `{name}` | {value} |" in method, name


def test_every_command_and_option_is_documented():
    usage = text("docs/usage.md")
    commands = cli.parser()._subparsers._group_actions[0].choices
    for name, command in commands.items():
        assert f"`{name}" in usage, name
        for option in command._option_string_actions:
            assert option in ("-h", "--help") or option in usage, option


def test_the_limits_in_the_docs_are_the_ones_in_the_code():
    said = text("docs/method.md") + text("docs/security.md")
    for limit in (
        f"{local.MAX_BYTES // 10**6} MB",
        f"{local.MAX_UNPACKED // 10**6} MB",
        f"{local.MAX_PARTS:,} parts",
        f"{drive.MAX_ANSWER_BYTES // 10**6} MB",
        f"{drive.MAX_CELLS_PER_FILE:,} cells",
        f"{readers.LONG_HEADING} characters",
    ):
        assert limit in said, limit
    assert f"extraction version {store.FACTS_VERSION}" in text("docs/architecture.md")


def test_the_published_numbers_are_the_measured_ones():
    said = text("docs/validation.md")
    readme = text("README.md")
    for which in ("development", "holdout"):
        result = json.loads(text(f"benchmark/results/{which}.json"))
        r = result["all"]
        for name in ("precision", "recall", "f1"):
            assert f"{r[name]:.1%}" in said, (which, name)
        for group in ("by property", "by format", "by basis", "by files in the Drive"):
            for name, g in result[group].items():
                if which == "holdout":
                    row = f"| {name} | {g['units']:,} | {g['tp']} | {g['fp']} | {g['fn']} |"
                    assert row in said, row
        if which == "holdout":
            for name in ("precision", "recall"):
                assert f"{r[name]:.1%}" in readme, name


def test_the_published_numbers_for_rules_are_the_measured_ones():
    said = text("docs/validation.md")
    lock = json.loads(text("benchmark/rules-holdout.lock.json"))
    assert run.fingerprint(rules_corpus.build("rules-holdout")) == lock["corpus"]
    result = json.loads(text("benchmark/results/rules-holdout.json"))
    assert result["corpus"] == lock["corpus"]
    for group in ("by scenario", "by check"):
        for name, g in result[group].items():
            row = f"| {name} | {g['units']:,} | {g['tp']} | {g['fp']} | {g['fn']} |"
            assert row in said, row
    assert f"{result['all']['tp']:,} of {result['all']['tp'] + result['all']['fn']:,}" in text(
        "README.md"
    )


def test_every_check_is_in_the_benchmark_for_rules():
    """No rule can be about the first two. The others came after the held-out set was locked,
    and are only in test_requirements. The documents say so."""
    later = {"several tab names", "heading without text", "separator", "typed bullet",
             "unresolved color", "narrow column", "import comment", "bullet color",
             "link without underline"}  # fmt: skip
    known = set(rules_corpus.FAMILIES)
    assert known == set(CHECKS) - {"file format", "duplicate name"} - later
    assert all(f"`{name}`" in text("docs/validation.md") for name in later)


def test_versions_agree():
    project = tomllib.loads(text("pyproject.toml"))["project"]
    version = drivenorm.__version__
    assert project["version"] == version
    assert f"version: {version}" in text("CITATION.cff")
    assert f"## {version}" in text("CHANGELOG.md")
    assert f"badge/release-v{version}-" in text("README.md")


def test_the_names_agree():
    name = "google-drive-document-quality-auditor"
    assert text("README.md").startswith(f"# {name}\n") and text("NOTICE").startswith(name)
    assert tomllib.loads(text("pyproject.toml"))["project"]["name"] == name
    assert f'title: "{name}"' in text("CITATION.cff")


def test_the_supported_versions_agree():
    """The badge says what CI runs."""
    versions = re.findall(r"\d\.\d\d", re.search(r"badge/python-(\S+)-blue", text("README.md"))[1])
    ran = re.search(r"python-version: \[(.*?)\]", text(".github/workflows/tests.yml"))[1]
    assert versions == re.findall(r"\d\.\d\d", ran)


def test_every_link_between_the_documents_leads_somewhere():
    def anchor(title):
        return re.sub(r"[^\w -]", "", title.lower()).strip().replace(" ", "-")

    pages = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *(ROOT / "docs").glob("*.md")]
    for page in pages:
        for target in re.findall(r"\]\((?!https?:)([^)]+)\)", page.read_text("utf-8")):
            path, _, part = target.partition("#")
            to = (page.parent / path).resolve() if path else page
            assert to.exists(), (page.name, target)
            if part:
                titles = re.findall(r"^#+ (.*)$", to.read_text("utf-8"), re.M)
                assert part in map(anchor, titles), (page.name, target)


def test_every_test_named_in_the_docs_exists():
    names = set()
    for path in (ROOT / "tests").glob("test_*.py"):
        names |= set(re.findall(r"^def (test_\w+)", path.read_text("utf-8"), re.M))
    named = set(re.findall(r"`(test_\w+)`", text("docs/testing.md")))
    files = {p.stem for p in (ROOT / "tests").glob("test_*.py")}
    assert named and named <= names | files, named - names - files
