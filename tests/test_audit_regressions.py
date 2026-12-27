"""One or more tests for each finding of the audit of version 0.1.

They go through the commands a person runs, against an in-memory Google Drive.
docs/testing.md maps each finding to its tests.
"""

from __future__ import annotations

import csv

import pytest

from drivenorm import demo
from drivenorm.baseline import Baseline
from drivenorm.compare import compare, duplicate_names
from drivenorm.facts import FileFacts
from drivenorm.rules import Exemption, Rules, RulesError, Settings, load_rules, parse_rules
from tests.support import (
    SHEET,
    FakeGoogle,
    committed,
    doc_json,
    http_error,
    run,
    sign_in,
    tidy_drive,
)

ODD = "document-number-003"


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def google(monkeypatch, home):
    return sign_in(monkeypatch, home, tidy_drive(FakeGoogle(), d3=("One\u2014two.",)))


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


# 1. Stale cached results


@pytest.mark.parametrize("error", [http_error(403, "no"), http_error(404), http_error(500)])
def test_a_changed_file_that_cannot_be_read_is_not_reported_from_the_old_copy(
    google, capsys, tmp_path, error
):
    out = tmp_path / "report.csv"
    run(capsys, "check", "--all", "--csv", out)
    assert [r["Found"] for r in rows(out) if r["What"] == "dash"] == ["em dash (once)"]

    google.change(ODD)
    google.fail["doc", ODD] = error
    out = tmp_path / "second.csv"
    code, said = run(capsys, "check", "--all", "--csv", out)
    assert code == 1
    assert not [r for r in rows(out) if r["What"] == "dash"]
    (gone,) = [r for r in rows(out) if r["What"] == "not checked"]
    assert gone["File"] == "Day #3" and "stale" in gone["Found"]
    assert "stale" in said

    google.fail.clear()
    out = tmp_path / "third.csv"
    code, _ = run(capsys, "check", "--all", "--csv", out)
    assert code == 0
    assert [r["Found"] for r in rows(out) if r["What"] == "dash"] == ["em dash (once)"]


# 2. Incomplete baseline promotion


def test_a_refresh_that_misses_a_file_keeps_the_old_baseline(google, capsys):
    run(capsys, "learn")
    _, before = run(capsys, "baseline")
    for fid in list(google.content):
        google.change(fid, doc_json("One\u2014two."))
    google.fail["doc", ODD] = http_error(403, "no")
    code, said = run(capsys, "learn", "--refresh")
    assert code != 0 and "kept" in said
    assert run(capsys, "baseline")[1] == before
    code, _ = run(capsys, "learn", "--refresh", "--allow-incomplete")
    after = run(capsys, "baseline")[1]
    assert after != before and "incomplete" in after


def test_a_refresh_that_is_cut_off_keeps_the_old_baseline(google, capsys):
    run(capsys, "learn")
    _, before = run(capsys, "baseline")
    for fid in list(google.content):
        google.change(fid, doc_json("One\u2014two."))
    google.fail["doc", ODD] = KeyboardInterrupt()
    code, _ = run(capsys, "learn", "--refresh")
    assert code == 130
    assert run(capsys, "baseline")[1] == before


# 3. Statistical denominators


def numbered(prefix, count, folder, feature=None, value="", having=0):
    out = []
    for n in range(count):
        name = f"{prefix}{n}"
        facts = FileFacts(name, name, "doc", "Google Doc", path=f"{folder}/{name}")
        facts.add("font", "Lora", 5)
        if feature and n < having:
            facts.add(feature, value)
        out.append(facts)
    return out


def test_exempt_files_do_not_dilute_a_share():
    files = numbered("w", 12, "Work", "placeholder", "[TBD]", having=4)
    files += numbered("h", 60, "Handouts")
    rules = Rules(exemptions=[Exemption("Handouts/*")])
    baseline = Baseline(rules, files)
    assert baseline.total("doc", "placeholder") == 12
    # 4 of 12 files have it, so it is not unusual. Counting the 60 made it look like 4 of 72.
    assert not [f for f in compare(files[0], baseline) if f.feature == "placeholder"]


def test_the_evidence_counts_only_files_that_can_say_something():
    files = numbered("w", 30, "Work")
    for f in files[:14]:
        f.add("dash", "hyphen")
    odd = numbered("odd", 1, "Work", "dash", "em dash", having=1)[0]
    (finding,) = [f for f in compare(odd, Baseline(Rules(), files)) if f.feature == "dash"]
    assert "14 of 14" in finding.evidence and "30" not in finding.evidence


# 4. Cache validity


def test_other_reading_settings_do_not_reuse_the_cache(google, capsys, tmp_path):
    grid = {"rowCount": 20, "columnCount": 1}
    book = {"sheets": [{"properties": {"title": "T", "sheetId": 0, "gridProperties": grid}}]}
    cells = [{"values": [{"formattedValue": f"row {n}"}]} for n in range(20)]
    google.add("spreadsheet-number-1", "Table", (book, {"T": {"rowData": cells}}), mime=SHEET)
    run(capsys, "check", "--all", "--max-rows", 5)
    first = len(google.reads("book"))
    docs = len(google.reads("doc"))
    run(capsys, "check", "--all", "--max-rows", 5)
    assert len(google.reads("book")) == first
    run(capsys, "check", "--all", "--max-rows", 50)
    assert len(google.reads("book")) > first
    assert len(google.reads("doc")) == docs  # rows do not matter to a document


def test_facts_from_another_extraction_version_are_read_again(google, capsys, monkeypatch):
    from drivenorm import store

    run(capsys, "check", "--all")
    count = len(google.reads("doc"))
    monkeypatch.setattr(store, "FACTS_VERSION", store.FACTS_VERSION + 1)
    code, said = run(capsys, "check", "--all")
    assert code == 2 and "learn --refresh" in said  # the baseline is from the old version too
    run(capsys, "learn", "--refresh")
    assert len(google.reads("doc")) == 2 * count


# 5. Exemptions


def test_a_full_exemption_covers_every_check():
    drive_files = demo.demo_drive()
    word = demo.friends_file()
    word.path, word.in_drive = "Handouts/" + word.name, True
    twin = FileFacts("twin", word.name, "doc", "Word", path=word.path)
    rules = parse_rules(
        '[[exempt]]\npath = "Handouts/*"\n'
        '[[place]]\nname = "Packing List: *"\nfolder = "Trips/Packing"\n'
        '[[rule]]\nfeature = "font"\nallowed = ["Georgia"]\n'
    )
    assert compare(word, Baseline(rules, drive_files)) == []
    assert duplicate_names([word, twin], rules) == []


def test_an_exemption_for_one_check_leaves_the_others():
    word = demo.friends_file()
    rules = Rules(exemptions=[Exemption("*", ("location", "file format"))])
    features = {f.feature for f in compare(word, Baseline(rules, demo.demo_drive()))}
    assert not features & {"location", "file format"}
    assert "dash" in features


# 6. Bullets by level


def bulleted(name, *values):
    facts = FileFacts(name, name, "doc", "Google Doc", path=f"N/{name}")
    for value in values:
        facts.add("bullet", value, 3)
    return facts


def test_each_bullet_level_has_its_own_habit():
    files = [bulleted(f"a{n}", "level 1: ●") for n in range(40)]
    files += [bulleted(f"b{n}", "level 1: ●", "level 2: ○") for n in range(11)]
    baseline = Baseline(Rules(), files)

    def bullets(facts):
        return [f for f in compare(facts, baseline) if f.feature == "bullet"]

    assert not bullets(bulleted("fine", "level 1: ●", "level 2: ○"))
    (finding,) = bullets(bulleted("odd", "level 1: ●", "level 2: ■"))
    assert "level 2: ■" in finding.found and "level 2: ○" in finding.advice
    assert "11 of 11" in finding.evidence


def test_a_correct_second_level_is_not_called_unusual():
    files = [bulleted(f"a{n}", "level 1: ●") for n in range(40)]
    files += [bulleted(f"b{n}", "level 1: ●", "level 2: ○") for n in range(3)]
    found = compare(bulleted("new", "level 1: ●", "level 2: ○"), Baseline(Rules(), files))
    assert [f.level for f in found if "bullet" in f.feature + f.found] == ["info"]


# 7. Configuration

RULE = '[[rule]]\nfeature = "font"\n'


@pytest.mark.parametrize(
    "text",
    [
        "[settings]\nmin_files = true",
        "[settings]\nmin_files = 2.5",
        "[settings]\nmin_files = 0",
        "[settings]\nmin_folder_files = -1",
        "[settings]\nnorm_share = 1.5",
        "[settings]\nnorm_share = nan",
        "[settings]\nrare_share = inf",
        "[settings]\nrare_share = -0.1",
        '[settings]\nnorm_share = "0.6"',
        "[settings]\nnorm_share = 0.2\nrare_share = 0.4",
        "settings = 3",
        "rule = 3",
        "[rule]\nfeature = 'font'\nallowed = ['A']",
        "[[place]]\nname = 3\nfolder = 'A'",
        "[[place]]\nname = 'A'\nfolder = ['A']",
        "[[exempt]]\npath = 3",
        RULE + "forbidden = []",
        RULE + 'allowed = ["A"]\npath = 3',
        '[[exempt]]\npath = "A"\nfeatures = []',
        RULE + 'allowed = ["A"]\nadvice = 3',
        RULE + 'allowed = ["A"]\nkinds = []',
        '[[rule]]\nfeature = "dash"\nforbidden = ["emdash"]',
        '[[rule]]\nfeature = "text color"\nforbidden = ["green"]',
        RULE + 'allowed = ["A"]\n' + RULE + 'forbidden = ["A"]',
        RULE + 'allowed = ["A"]\n' + RULE + 'allowed = ["B"]',
    ],
)
def test_wrong_settings_and_rules_are_refused(text):
    with pytest.raises(RulesError):
        parse_rules(text)


def test_rules_for_different_places_do_not_contradict():
    text = RULE + 'allowed = ["A"]\nkinds = ["doc"]\n' + RULE + 'allowed = ["B"]\nkinds = ["sheet"]'
    assert len(parse_rules(text).rules) == 2
    text = RULE + 'allowed = ["A"]\n' + RULE + 'allowed = ["B"]\npath = "Work/*"'
    assert len(parse_rules(text).rules) == 2


@pytest.mark.parametrize("rows_given", ["0", "-5", "2.5", "many"])
def test_max_rows_must_be_a_whole_number_above_zero(rows_given, capsys):
    with pytest.raises(SystemExit):
        run(capsys, "check", "--all", "--max-rows", rows_given)


# 8. Accounts


def test_another_account_does_not_see_the_first_ones_baseline(
    google, capsys, monkeypatch, home, tmp_path
):
    run(capsys, "learn")
    other = FakeGoogle("account-b")
    for n in range(12):
        other.add(f"other-document-{n:03}", f"Memo {n}", doc_json("One\u2014two."))
    sign_in(monkeypatch, home, other)
    out = tmp_path / "b.csv"
    code, said = run(capsys, "check", "--all", "--csv", out)
    assert code == 0 and "First run" in said
    assert "12 files checked" in said
    assert not [r for r in rows(out) if r["What"] == "dash"]  # normal in this Drive

    sign_in(monkeypatch, home, google)
    _, said = run(capsys, "check", "--all")
    assert "First run" not in said and "14 files checked" in said


# 9. Ownership


def test_a_link_to_someone_elses_file_needs_a_clear_yes(google, capsys):
    run(capsys, "learn")
    fid = "a-file-somebody-shared"
    google.add(fid, "Theirs", doc_json("One\u2014two."), ownedByMe=False)
    code, said = run(capsys, "check", fid)
    assert code == 2 and "--shared" in said
    assert fid not in google.reads("doc")
    code, said = run(capsys, "check", fid, "--shared")
    assert code == 0 and "em dash" in said
    assert "15" not in run(capsys, "baseline")[1].splitlines()[0]  # it did not join the baseline


# 10. Partly understood rules


def test_a_list_that_is_partly_understood_does_not_replace_rules(home, google, capsys, tmp_path):
    good, partly = tmp_path / "good.txt", tmp_path / "partly.txt"
    good.write_text("Use Georgia in Docs\n", "utf-8")
    partly.write_text("Use Lato in Docs\nMake it pop\n", "utf-8")
    assert run(capsys, "rules", good, "--save")[0] == 0
    before = (home / "rules.toml").read_text("utf-8")
    code, said = run(capsys, "rules", partly, "--save")
    assert code == 1 and "--accept-partial" in said
    assert (home / "rules.toml").read_text("utf-8") == before
    run(capsys, "rules", partly, "--save", "--accept-partial")
    assert load_rules(home / "rules.toml").rules[0].allowed == ("Lato",)


def test_a_new_list_keeps_settings_and_exemptions(home, google, capsys, tmp_path):
    (home / "rules.toml").write_text(
        '[settings]\nmin_files = 7\n[[exempt]]\npath = "Handouts/*"\n', "utf-8"
    )
    new = tmp_path / "new.txt"
    new.write_text("Use Lato in Docs\n", "utf-8")
    run(capsys, "rules", new, "--save")
    rules = load_rules(home / "rules.toml")
    assert rules.settings == Settings(min_files=7)
    assert rules.exemptions == [Exemption("Handouts")]


# 11. The tool's own reports


def test_reports_do_not_become_part_of_the_drive_they_describe(google, capsys):
    run(capsys, "check", "--all", "--sheet")
    assert len(google.made) == 1
    code, said = run(capsys, "learn", "--refresh")
    assert code == 0 and "Baseline of 14 files" in said
    assert "14 files checked" in run(capsys, "check", "--all")[1]


# 12 and 13. Report creation


@pytest.mark.parametrize("error", [TimeoutError(), ConnectionResetError(), http_error(503)])
def test_a_report_whose_creation_reply_is_lost_is_not_made_twice(google, capsys, error):
    google.fail["create", "*"] = [committed(error)]
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0
    (made,) = google.made
    assert made["webViewLink"] in said and "INCOMPLETE" not in made["name"]


def test_an_interrupted_report_says_so_and_is_finished_later(google, capsys):
    google.fail["values", "*"] = [None, *[http_error(403, "no")] * 20]
    code, _ = run(capsys, "check", "--all", "--sheet")
    assert code != 0
    (made,) = google.made
    assert "INCOMPLETE" in made["name"]
    google.fail.clear()
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0
    (again,) = google.made
    assert again["id"] == made["id"] and "INCOMPLETE" not in again["name"]
    assert again["webViewLink"] in said


def test_the_same_report_is_not_saved_twice(google, capsys):
    run(capsys, "check", "--all", "--sheet")
    code, _ = run(capsys, "check", "--all", "--sheet")
    assert code == 0 and len(google.made) == 1
