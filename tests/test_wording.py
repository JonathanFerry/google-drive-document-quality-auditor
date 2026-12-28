"""The exact words and numbers of findings and summaries. Found by breaking the code on
purpose: these are the breaks that no other test noticed."""

from __future__ import annotations

from collections import Counter

import pytest

from drivenorm import publish, report
from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.compare import amount, compare, duplicate_names, judge, percent
from drivenorm.rules import Exemption, Place, Rule, Rules
from drivenorm.store import BaselineInfo, status_of
from tests.support import FakeGoogle, doc_json, run, sign_in, tidy_drive
from tests.test_statistics import NEW, flagged, make


def test_shares_are_never_rounded_to_all_or_none():
    assert [percent(x) for x in (0, 0.009, 0.01, 0.5, 0.99, 0.991, 1)] == [
        "0%", "under 1%", "1%", "50%", "99%", "over 99%", "100%",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (("font", "doc", 1), "1 character"),
        (("font", "slide", 1200), "1,200 characters"),
        (("font", "sheet", 2), "2 times"),
        (("dash", "doc", 1), "once"),
    ],
)
def test_amounts(args, said):
    assert amount(*args) == said


def test_what_a_rule_says_and_how_many_files_share_the_problem():
    files = [make(n, dash="em dash" if n < 5 else "hyphen", font="Lora") for n in range(20)]
    odd = make(99, dash="em dash", font="Arial")
    never = Rules([Rule("dash", forbidden=("em dash",)), Rule("font", allowed=("Lora", "Inter"))])
    found = flagged(odd, files, never)
    assert found["dash"].evidence == (
        "Your rule; 5 of 20 comparable Google Docs (25%) also have this"
    )
    assert found["dash"].advice == "Change it"
    assert found["font"].advice == "Use Lora or Inter"
    own = Rules([Rule("dash", forbidden=("em dash",), advice="Ask first")])
    assert flagged(odd, files, own)["dash"].advice == "Ask first"
    assert flagged(odd, [], never)["dash"].evidence == "Your rule"
    none = Rules([Rule("placeholder", allowed=())])
    assert flagged(make(1, placeholder="[TBD]"), files, none)["placeholder"].advice == "Remove it"


def test_colors_from_a_rule_have_no_share_because_they_are_counted_in_groups():
    files = [make(n, **{"text color": "#ff0000"}) for n in range(20)]
    rules = Rules([Rule("text color", forbidden=("#ff0000",))])
    odd = make(99, **{"text color": "#ff0000"})
    assert flagged(odd, files, rules)["text color"].evidence == "Your rule"


def test_places_are_named_in_full():
    bills = [make(n, folder="", name=f"Bill: {n}") for n in range(8)]
    away = make(99, folder="Else", name="Bill: 99")
    found = flagged(away, bills)["location"]
    assert found.evidence == "8 of your 8 other 'Bill: …' files are in the top of the Drive"
    assert found.advice == "Consider putting it in the top of the Drive"
    here = make(98, folder="", name="Bill: 98")
    assert flagged(here, bills) == {}
    two = Rules([], [Place("Bill: *", "A"), Place("Bill: *", "B")])
    assert flagged(away, bills, two)["location"].advice == "Put it in A or B"


def test_a_loose_file_is_unusual_only_when_there_are_enough_others():
    loose = make(99, folder="")
    assert "location" not in flagged(loose, [make(n) for n in range(9)])
    found = flagged(loose, [make(n) for n in range(10)])["location"]
    assert found.evidence == "10 of your 10 other files are in a folder"


def test_a_misplaced_file_is_not_also_judged_by_the_names_around_it():
    style = {"name style": "Title #1"}
    files = [make(n, **style) for n in range(20)]
    files += [make(50 + n, folder="Bills", name=f"Bill: {n}") for n in range(8)]
    odd = make(99, name="Bill: 9", **{"name style": "Category: Title"})
    assert set(flagged(odd, files)) == {"location"}


def test_one_word_file_among_many():
    files = [make(n) for n in range(12)] + [make(50, fmt="Word"), make(51, fmt="Word")]
    found = flagged(make(99, fmt="Word"), files)["file format"]
    assert found.evidence == "Your baseline has 2 other Word files and 12 Google Docs"
    one = flagged(make(99, fmt="Word"), files[:13])["file format"]
    assert one.evidence.startswith("Your baseline has 1 other Word file and")
    many = [make(n, fmt="Word") for n in range(12)]
    assert "file format" not in flagged(make(99, fmt="Word"), many)


def test_duplicates_respect_either_kind_of_exemption():
    same = [make(n, name="Plan") for n in (1, 2)]
    for features in ((), ("duplicate name",)):
        assert duplicate_names(same, Rules(exemptions=[Exemption("T/*", features)])) == []
    other = Rules(exemptions=[Exemption("T/*", ("dash",))])
    assert [f.found for f in duplicate_names(same, other)] == ["2 files", "2 files"]


# --- habits that are too common to be unusual ---


def shared(*files):
    audit = run_audit(
        "x", [status_of(f) for f in files], Baseline(Rules(), files), None, max_rows=5
    )
    return audit.common, audit.unjudged


def many(having):
    files = [make(n, dash="em dash" if n < having else "hyphen") for n in range(20)]
    for f in files[:having]:
        f.add("placeholder", "[TBD]")
    return shared(*files)


def test_a_mistake_that_many_files_share_is_listed():
    both = ["dash: em dash (3 of 20 files)", "placeholder (3 of 20 files)"]
    assert many(3) == ({"doc": both}, {})
    assert many(2) == many(0) == ({}, {})  # unusual enough for findings; none
    assert many(10) == ({}, {"doc": ["dash", "placeholder"]})


def test_each_kind_of_file_is_listed_apart():
    files = [make(n, dash="em dash" if n < 3 else "hyphen") for n in range(20)]
    sheets = [make(50 + n, kind="sheet", fmt="Google Sheet", dash="en dash") for n in range(4)]
    common, unjudged = shared(*files, *sheets)
    assert list(common) == ["doc"] and unjudged == {"sheet": ["dash"]}


def test_the_summary_lists_the_first_ten_and_counts_the_rest():
    files = [make(n) for n in range(40)]
    for k in range(12):
        for f in files[k * 3 % 28 : k * 3 % 28 + 5]:
            f.add("placeholder" if k == 0 else "font", f"Odd {k}", 9)
    for f in files:
        f.add("font", "Lora", 1 if f.counts else 5)
    audit = run_audit(
        "x", [status_of(f) for f in files], Baseline(Rules(), files), None, max_rows=5
    )
    shared = sum(map(len, audit.common.values()))
    said = report.summary(audit).split("too common to report:")[1]
    if shared > report.SHOWN:
        assert f"… and {shared - report.SHOWN:,} more" in said
    assert said.count("Google Docs: ") == min(shared, report.SHOWN) > 0


# --- summaries and tables ---


def test_the_summary_counts_files_not_findings():
    files = [make(n, dash="hyphen", font="Lora") for n in range(20)]
    odd = [make(50, dash="em dash", font="Arial"), make(51, dash="em dash")]
    audit = run_audit(
        "x", [status_of(f) for f in files + odd], Baseline(Rules(), files), None, max_rows=5,
        unsupported={"application/pdf": 2, "image/png": 1},
    )  # fmt: skip
    first, second, last = report.summary(audit).splitlines()
    assert first == "22 files checked, 2 with differences: 0 to fix, 3 to review"
    assert second == "3 of other types, such as PDFs, are not checked"
    assert last.startswith("Report ") and "no baseline" in last
    alone = run_audit("x", [status_of(odd[0])], Baseline(Rules(), files), None, max_rows=5)
    assert report.summary(alone).startswith("1 file checked, 1 with differences")


def test_one_file_alone_says_what_could_not_be_judged():
    files = [make(n, dash="hyphen") for n in range(4)]
    alone = run_audit("x", [status_of(NEW)], Baseline(Rules(), files), None, max_rows=5)
    assert [f.found for f in alone.findings] == ["dash"]
    both = [status_of(NEW), status_of(files[0])]
    together = run_audit("x", both, Baseline(Rules(), files), None, max_rows=5)
    assert together.findings == [] and together.unjudged == {"doc": ["dash"]}


def test_about_tells_which_baseline_and_what_it_misses():
    files = [make(n, dash="em dash" if n < 3 else "hyphen", font="x") for n in range(20)]
    info = BaselineInfo("abc123", "2026-01-02T03:04:05+00:00", 20, 2, 2)
    statuses = [status_of(f) for f in files]
    audit = run_audit("whole Drive", statuses, Baseline(Rules(), files), info, max_rows=1234)
    about = report.about(audit)
    rows = dict((r[0], r[1]) for r in about)
    assert rows["Baseline"] == "abc123, 20 files, recorded 2026-01-02T03:04:05+00:00"
    assert rows["Baseline misses"] == "2 files that could not be read"
    assert rows["Too common to report"] == "Google Docs: dash: em dash (3 of 20 files)"
    assert rows["Rows read per tab"] == "at most 1,234"
    assert rows["Files complete"].startswith("20: ")
    assert {len(r) for r in about} == {2}
    said = report.describe_baseline(Baseline(Rules(), files), info)
    assert "recorded 2026-01-02 (ID abc123)" in said and "2 files could not be read" in said


def test_a_baseline_in_words():
    files = [make(n, folder="", name=f"Bill: {n}", dash="hyphen", quotes="curly")
             for n in range(8)]  # fmt: skip
    files[0].counts["quotes"] = Counter({"straight": 1})
    files += [make(20 + n, folder="A/B", font=f"Font {n % 6}") for n in range(12)]
    rules = Rules(exemptions=[Exemption("A/B/F20")])
    info = BaselineInfo("a", "2026-01-02", 20, 0, 2)
    said = report.describe_baseline(Baseline(rules, files), info).splitlines()
    assert "  1 more are exempt by your rules" in said
    assert "  8 files at the top of the Drive" in said
    assert "  1 folders with files, up to 2 deep" in said
    assert "  'Bill: …' files: 8 of 8 in (top)" in said
    assert "  quotes: not enough to judge (8 files)" in said
    assert "  dash: hyphen (8 of 8 files, 100%)" in said  # few, but all of them
    assert "  font: no single habit in 11 files, so nothing is reported" in said


def test_codes_for_the_terminal_are_shown_not_obeyed(capsys):
    odd = make(1, name="a\x1b[2J\u202egnp.\nexe", placeholder="[TBD]")
    said = report.to_text(compare(odd, Baseline(Rules([Rule("placeholder", allowed=())]))))
    assert "\x1b" not in said and "\u202e" not in said
    assert said.splitlines()[0] == "T/a\\u001b[2J\\u202egnp. exe"


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t=", " =", "\n=", "＝"])
def test_every_start_of_a_formula_is_marked_as_text(start):
    assert report._plain(f"{start}1+1") == f"'{start}1+1"
    assert report._plain("a=1") == "a=1"


# --- a long report ---


def test_a_report_longer_than_one_request(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(publish, "BATCH", 5)
    google = sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))
    google.change("document-number-003", doc_json("One\u2014two."))
    assert run(capsys, "check", "--all", "--sheet")[0] == 0
    (made,) = google.made
    names = [row[1] for row in google.grids[made["id"]]["Files details"]]
    assert names == ["File", *sorted(f"Day #{n}" for n in range(14))]
    assert google.grids[made["id"]]["Findings details"][0] == report.COLUMNS
    assert run(capsys, "check", "--all", "--sheet")[1].count("https://") == 1
    assert len(google.made) == 1


# --- why something was not judged ---


def why(facts, files, rules=None):
    return [str(g) for g in judge(facts, Baseline(rules or Rules(), files)).gaps]


def test_the_reason_changes_at_the_border():
    mixed = [make(n, dash=["hyphen", "en dash"][n % 2]) for n in range(10)]
    assert why(NEW, mixed[:9]) == ["dash: too few comparable files"]
    assert why(NEW, mixed) == ["dash: no clear habit"]


def test_what_a_rule_settles_is_not_called_unjudged():
    never = Rules([Rule("dash", forbidden=("em dash",))])
    assert why(NEW, [], never) == []


def test_a_file_that_is_not_in_the_drive_has_no_folder_to_compare_with():
    away = make(99, **{"name style": "Title"})
    assert why(away, []) == ["name style: too few comparable files"]
    away.in_drive = False
    assert why(away, []) == ["name style: its folder is not in your Drive"]


def test_an_office_file_needs_a_clear_majority_of_google_files():
    google = [make(n) for n in range(12)]
    word = [make(50 + n, fmt="Word") for n in range(9)]
    levels = [compare(make(99, fmt="Word"), Baseline(Rules(), google + word[:n]))[0].level
              for n in (8, 9)]  # fmt: skip
    assert levels == ["review", "info"]  # 12 of 20 is 60%, 12 of 21 is not
