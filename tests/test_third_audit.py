"""One test or more for every finding of the independent audit of version 0.2.0.
Each failed on 0.2.0 before its fix."""

from __future__ import annotations

import csv
import itertools
import json
import random
import sqlite3

import pytest

from drivenorm import store
from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.compare import duplicate_names
from drivenorm.facts import FileFacts
from drivenorm.report import to_csv
from drivenorm.rules import Rules, RulesError, parse_rules
from drivenorm.store import FileStatus, Store, StoreError, status_of
from tests.support import FakeGoogle, doc_json, run, sign_in, tidy_drive
from tests.test_statistics import make


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def google(monkeypatch, home):
    return sign_in(monkeypatch, home, tidy_drive(FakeGoogle()))


def rule(feature="font", **more):
    lines = [f"{k} = {json.dumps(v)}" for k, v in {"feature": feature, **more}.items()]
    return "[[rule]]\n" + "\n".join(lines) + "\n"


# --- 1. rules that together leave nothing allowed ---

FINANCE = (
    rule(allowed=["Arial", "Calibri"])
    + rule(path="Finance", forbidden=["Arial"])
    + rule(path="*/2026", forbidden=["Calibri"])
)


def test_overlapping_folders_that_leave_no_font_are_refused():
    with pytest.raises(RulesError) as error:
        parse_rules(FINANCE)
    said = str(error.value)
    assert "Finance/2026" in said  # a place where it goes wrong
    assert "Arial" in said and "Calibri" in said and "font" in said  # and why
    assert "'*/2026'" in said and "'Finance'" in said


@pytest.mark.parametrize(
    "way_out",
    [
        rule(path="Finance*/2026", allowed=["Georgia"]),  # the smaller part has its own answer
        '[[exempt]]\npath = "Finance*/2026"\n',
        '[[exempt]]\npath = "Finance*/2026"\nfeatures = ["font"]\n',
    ],
)
def test_a_way_out_for_the_overlap_is_accepted(way_out):
    assert parse_rules(FINANCE + way_out)


def test_rules_that_never_meet_are_accepted():
    apart = [
        rule(allowed=["Arial", "Calibri"], kinds=["doc"])
        + rule(path="Finance", forbidden=["Arial"], kinds=["doc"])
        + rule(path="*/2026", forbidden=["Calibri"], kinds=["sheet"]),
        rule(allowed=["Arial", "Calibri"])
        + rule(path="Finance", forbidden=["Arial"])
        + rule(path="Health", forbidden=["Calibri"]),
        # The closest "only these" outranks what is forbidden in a larger part.
        rule(path="*/2026", forbidden=["Arial"]) + rule(path="Finance/Reports", allowed=["Arial"]),
    ]
    for text in apart:
        assert parse_rules(text)


def test_a_conflict_in_one_kind_of_file_only_is_found():
    text = rule(allowed=["Arial"]) + rule(path="A*", kinds=["slide"], forbidden=["arial"])
    with pytest.raises(RulesError, match="slide"):
        parse_rules(text)


def test_palette_colors_can_be_used_up_too():
    from drivenorm.colors import GOOGLE_PALETTE

    half = sorted(GOOGLE_PALETTE)
    text = (
        rule("text color", allowed=["google palette"])
        + rule("text color", path="A*", forbidden=half[:40])
        + rule("text color", path="*B", forbidden=half[40:])
    )
    with pytest.raises(RulesError, match="text color"):
        parse_rules(text)


@pytest.mark.parametrize("feature", ["font", "body text size", "line spacing", "text size"])
def test_what_every_file_has_cannot_be_ruled_out(feature):
    with pytest.raises(RulesError, match="always"):
        parse_rules(rule(feature, allowed=[]))
    assert parse_rules(rule("text color", allowed=[]))  # text can do without a color


def test_the_search_for_conflicts_agrees_with_trying_every_path():
    """Random rules. The reader refuses them exactly when some path has no value left."""
    rng = random.Random(3)
    parts = ["A", "B", "C"]
    paths = ["/".join(p) for n in (1, 2, 3, 4) for p in itertools.product(parts, repeat=n)]
    patterns = ["*", "A", "B", "A/B", "*/B", "*/C", "A/*/C", "B/C", "*B*"]
    refused = 0
    for _ in range(400):
        chosen = []
        for _ in range(rng.randint(2, 5)):
            values = rng.sample(["Arial", "Calibri", "Georgia"], rng.randint(1, 2))
            chosen.append((rng.choice(patterns), rng.choice(["allowed", "forbidden"]), values))
        text = "".join(rule(path=p, **{how: values}) for p, how, values in chosen)
        rules = Rules([parse_rules(rule(path=p, **{how: v})).rules[0] for p, how, v in chosen])

        def stuck(path, rules=rules):
            found = rules.find("doc", path, "font")
            allowed = [r.allowed for r in found if r.allowed]
            return bool(allowed) and all(
                any(r.breaks(v) for r in found) for v in ("Arial", "Calibri", "Georgia")
            )

        bad = any(stuck(p) for p in paths)
        try:
            parse_rules(text)
        except RulesError as error:
            refused += 1
            if "leave" in str(error):
                assert bad, (text, str(error))
        else:
            assert not bad, text
    assert 50 < refused < 350


def test_rules_too_tangled_to_check_are_refused_not_waved_through():
    many = "".join(rule(path=f"*word{n}*x*", forbidden=[f"F{n}"]) for n in range(40))
    with pytest.raises(RulesError, match="too many"):
        parse_rules(rule(allowed=[f"F{n}" for n in range(41)]) + many)


# --- 2. what was written is what was sent ---


def finished(google, capsys):
    assert run(capsys, "check", "--all", "--sheet")[0] == 0
    (made,) = google.made
    return google.grids[made["id"]]


@pytest.mark.parametrize("changed", ["DayX#0", "Day  #0", "Day\u200b #0", "Day\u00a0#0"])
def test_a_space_or_a_hidden_character_makes_a_difference(google, capsys, changed):
    google.add("odd-one-out-000", "Day #0", doc_json("One — two."))
    cells = finished(google, capsys)
    row = next(r for r in cells["Files details"] if r[1] == "Day #0")
    row[1] = changed
    run(capsys, "check", "--all", "--sheet")
    assert len(google.made) == 2  # the first is no longer what was sent
    row[1] = "Day #0"


def test_a_report_that_google_stored_differently_is_never_called_finished(
    google, capsys, monkeypatch
):
    real = google._values_update

    def squeeze(body, **more):
        rows = [[v.replace("#0", "# 0") for v in r] for r in body["values"]]
        return real(body={"values": rows}, **more)

    monkeypatch.setattr(google, "_values_update", squeeze)
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 2 and "is not what was sent" in said
    assert google.made[0]["name"].startswith("INCOMPLETE")


def test_control_characters_are_shown_and_not_dropped(google, capsys):
    google.add("control-character", "A\x07B\nC", doc_json("One - two."))
    cells = finished(google, capsys)
    names = [r[1] for r in cells["Files details"]]
    assert "A\\u0007B\\u000aC" in names


# --- 3. the same check is the same report ---


def test_reading_a_file_again_does_not_make_another_report(google, capsys, home, monkeypatch):
    finished(google, capsys)
    monkeypatch.setattr(store, "now", lambda: "2031-01-01T00:00:00+00:00")
    db = sqlite3.connect(next(home.glob("accounts/*/drive.sqlite")))
    with db:
        db.execute("UPDATE files SET settings = 'other'")  # so all are read again
    db.close()
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0 and "already saved" in said and len(google.made) == 1


def test_an_edited_time_is_an_edit(google, capsys):
    cells = finished(google, capsys)
    cells["Files details"][1][6] = "last week"
    run(capsys, "check", "--all", "--sheet")
    assert len(google.made) == 2


def test_a_report_on_a_later_page_of_the_search_is_found(google, capsys):
    finished(google, capsys)
    (report,) = google.made
    # Copies that a person made carry the same mark. They come first and fill a page.
    copies = {}
    for n in range(20):
        copies[f"copy-{n}"] = report | {"id": f"copy-{n}", "createdTime": "2020"}
        google.grids[f"copy-{n}"] = {"FINDINGS": [["changed"]]}
        google.tabs[f"copy-{n}"] = {"FINDINGS": 0}
    google.metas = copies | google.metas
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0 and "already saved" in said and len(google.made) == 1


def test_two_runs_do_not_publish_at_the_same_time(google, capsys, home):
    finished(google, capsys)
    (path,) = home.glob("accounts/*/drive.sqlite")
    account = path.parent.name
    other = Store(path, account)
    with other.publishing():
        code, said = run(capsys, "check", "--all", "--sheet")
    other.close()
    assert code == 2 and "still running" in said


# --- 4. what was checked, file by file and check by check ---


def audit_of(files, rules=None, **more):
    baseline = Baseline(rules or Rules(), files)
    listed = [status_of(f) if isinstance(f, FileFacts) else f for f in more.pop("listed", files)]
    return run_audit("test", listed, baseline, None, max_rows=5000, **more)


def test_the_kinds_of_coverage_are_told_apart():
    same = [make(n, dash="hyphen", quotes="curly") for n in range(12)]
    odd = make(20, dash="em dash", quotes="curly")
    thin = make(21, dash="hyphen", arrow="→")
    part = make(22, dash="hyphen", notes=["Only half of it was read"])
    gone = FileStatus("id23", "F23", "T/F23", "Google Doc", store.UNREADABLE, "Google answered 500")
    old = FileStatus("id24", "F24", "T/F24", "Google Doc", store.STALE, "Google answered 500")
    free = make(25, folder="Private", dash="em dash")
    rules = parse_rules('[[exempt]]\npath = "Private"\n')
    audit = audit_of([*same, odd, thin], rules, listed=[*same, odd, thin, part, gone, old, free])
    by_name = {c.name: c for c in audit.coverage}
    assert by_name["F0"].status == "fully checked, no differences"
    assert by_name["F20"].status == "fully checked, with differences"
    assert by_name["F21"].status == "read in full, some checks could not be judged"
    assert by_name["F22"].status == "read in part"
    assert by_name["F23"].status == "not checked: unreadable"
    assert by_name["F24"].status == "not checked: stale"
    assert by_name["F25"].status == "exempt"

    assert by_name["F0"].checks["dash"] == "complies"
    assert by_name["F20"].checks["dash"] == "differs"
    assert by_name["F21"].checks["arrow"] == "not enough evidence"
    assert by_name["F0"].checks["arrow"] == "nothing to check"
    assert by_name["F22"].checks["placeholder"] == "read in part"
    assert by_name["F0"].checks["placeholder"] == "complies"
    assert by_name["F0"].checks["error cell"] == "not for this type"
    assert set(by_name["F25"].checks.values()) == {"exempt"}
    assert set(by_name["F23"].checks.values()) == {"not checked"}


def test_a_single_exempt_check_shows_as_exempt():
    rules = parse_rules('[[exempt]]\npath = "T"\nfeatures = ["dash"]\n')
    files = [make(n, dash="hyphen") for n in range(12)]
    assert audit_of(files, rules).coverage[0].checks["dash"] == "exempt"


def test_a_finished_run_is_not_the_same_as_full_coverage():
    files = [make(n, dash="hyphen") for n in range(12)]
    gone = FileStatus("id23", "F23", "T/F23", "Google Doc", store.UNREADABLE, "Google answered 500")
    part = make(22, dash="hyphen", notes=["Only half of it was read"])
    for listed, full in ((files, True), ([*files, gone], False), ([*files, part], False)):
        data = json.loads(audit_of(files, listed=listed).to_json())
        assert data["run_finished"] is True
        assert data["all_files_read_in_full"] is full


def test_coverage_is_in_every_kind_of_report(google, capsys, tmp_path):
    google.add("photo-of-a-house", "House", b"", mime="image/png")
    google.add("another-photo-01", "Garden", b"", mime="image/png")
    out = [tmp_path / "a.csv", tmp_path / "a.json"]
    assert run(capsys, "check", "--all", "--sheet", "--csv", out[0], "--json", out[1])[0] == 0
    cells = google.grids[google.made[0]["id"]]
    head, *lines = cells["Coverage"]
    assert len(lines) == 14 and head[:2] == ["Coverage", "File"] and "dash" in head
    data = json.loads(out[1].read_text("utf-8"))
    assert len(data["coverage"]["files"]) == 14
    assert data["coverage"]["files"][0]["checks"]["dash"] == "complies"
    assert data["coverage"]["unsupported"] == {"image/png": 2}
    rows = list(csv.DictReader(out[0].read_text("utf-8-sig").splitlines()))
    assert len([r for r in rows if r["Level"] == "coverage"]) == 14
    assert ["Not supported: image/png", "2 files: not checked"] in cells["About"]


# --- 5. a folder is its ID, not its name ---


def two_folders(google):
    google.metas["one"] = {"id": "one", "name": "Reports", "mimeType": google_folder(),
                           "parents": ["root"]}  # fmt: skip
    google.metas["two"] = google.metas["one"] | {"id": "two"}
    return "one", "two"


def google_folder():
    return "application/vnd.google-apps.folder"


def test_the_same_name_in_two_folders_of_one_name_is_no_duplicate(google, capsys):
    one, two = two_folders(google)
    google.add("first-of-the-pair", "Plan", doc_json("One - two."), one)
    google.add("other-of-the-pair", "Plan", doc_json("One - two."), two)
    assert "duplicate name" not in run(capsys, "check", "--all")[1]
    google.add("third-of-the-pair", "Plan", doc_json("One - two."), two)
    assert run(capsys, "check", "--all")[1].count("duplicate name") == 2


def test_each_folder_has_a_naming_habit_of_its_own(google, capsys):
    one, two = two_folders(google)
    for n in range(6):
        google.add(f"colon-names-0000{n}", f"Note: {'abcdef'[n]}", doc_json("One - two."), one)
        google.add(f"plain-names-0000{n}", f"Plan {'abcdef'[n]}", doc_json("One - two."), two)
    said = run(capsys, "check", "--all")[1]
    assert "name style" not in said.partition("files checked")[0]
    google.add("plain-in-the-other", "Plan z", doc_json("One - two."), one)
    said = run(capsys, "check", "--all")[1]
    assert "6 of the 6 other files in this folder are named 'Category: Title'" in said


def test_a_file_moved_between_folders_of_one_name_is_read_again(google, capsys):
    one, two = two_folders(google)
    google.add("first-of-the-pair", "Plan", doc_json("One - two."), one)
    google.add("other-of-the-pair", "Plan", doc_json("One - two."), two)
    run(capsys, "check", "--all")
    google.metas["other-of-the-pair"]["parents"] = [one]  # Google keeps the modified time
    assert run(capsys, "check", "--all")[1].count("duplicate name") == 2


def test_a_rule_can_name_one_folder_by_its_id(google, capsys, home):
    one, two = two_folders(google)
    google.add("first-of-the-pair", "Plan A", doc_json("One — two."), one)
    google.add("other-of-the-pair", "Plan B", doc_json("One — two."), two)
    (home / "rules.toml").write_text(
        rule("dash", path="id:two", forbidden=["em dash"])
        + '[[exempt]]\npath = "id:one"\n', "utf-8")  # fmt: skip
    said = run(capsys, "check", "--all")[1]
    assert "1 to fix" in said and "1 exempt" in said and "Plan B" in said


def test_a_rule_that_fits_two_folders_of_one_name_says_so(google, capsys, home):
    one, two = two_folders(google)
    google.add("first-of-the-pair", "Plan A", doc_json("One - two."), one)
    google.add("other-of-the-pair", "Plan B", doc_json("One - two."), two)
    (home / "rules.toml").write_text(rule("dash", path="Reports", forbidden=["em dash"]), "utf-8")
    said = run(capsys, "check", "--all")[1]
    assert "'Reports' is 2 folders" in said and "id:one" in said and "id:two" in said


def test_a_slash_in_a_name_is_not_a_folder():
    """'A/B' the file and 'B' in folder 'A' have the same path but not the same place."""
    flat = FileFacts("1", "A/B", "doc", "Google Doc", path="A/B", folder_ids=["root"])
    deep = FileFacts("2", "B", "doc", "Google Doc", path="A/B", folder_ids=["a", "root"])
    assert duplicate_names([flat, deep], Rules()) == []


# --- 6. a report without findings still says what it is ---


def test_a_csv_without_findings_holds_the_run(tmp_path):
    files = [make(n, dash="hyphen") for n in range(12)]
    audit = audit_of(files)
    assert not audit.findings
    out = tmp_path / "empty.csv"
    to_csv(audit, out)
    rows = list(csv.DictReader(out.read_text("utf-8-sig").splitlines()))
    about = {r["What"]: r["Found"] for r in rows if r["Level"] == "run"}
    assert about["Result"] == "no differences found in 12 files checked"
    assert about["Report"] == audit.report_id and about["Created"] == audit.created
    assert about["Every file read in full"] == "yes"
    assert "Baseline" in about and "Rules" in about and "Setting min_files" in about
    assert all(r["Report"] == audit.report_id for r in rows)


def test_nothing_found_in_nothing_checked_is_not_a_clean_result(tmp_path):
    gone = FileStatus("id23", "F23", "T/F23", "Google Doc", store.UNREADABLE, "Google answered 500")
    audit = audit_of([], listed=[gone])
    out = tmp_path / "none.csv"
    to_csv(audit, out)
    assert "no file could be checked" in out.read_text("utf-8-sig")


# --- 7. a store that cannot be opened ---


def test_a_store_that_does_not_open_gives_a_plain_message(monkeypatch, tmp_path):
    def refuse(*_, **__):
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(sqlite3, "connect", refuse)
    with pytest.raises(StoreError, match="unable to open"):
        Store(tmp_path / "s.sqlite", "a")


def test_a_store_that_fails_later_gives_a_plain_message(google, capsys, monkeypatch):
    def full(*_, **__):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(Store, "save", full)
    code, said = run(capsys, "check", "--all")
    assert code == 2 and "disk is full" in said and "Traceback" not in said


def test_damaged_content_in_a_healthy_store_gives_a_plain_message(google, capsys, home):
    run(capsys, "check", "--all")
    db = sqlite3.connect(next(home.glob("accounts/*/drive.sqlite")))
    with db:
        db.execute("UPDATE files SET facts = '{\"half\": '")
    db.close()
    code, said = run(capsys, "check", "--all")
    assert code == 2 and "damaged" in said and "Traceback" not in said


def test_a_store_of_the_last_version_is_taken_over(tmp_path):
    """Version 0.2 made schema 2. Its baseline and its list of reports are worth keeping."""
    path = tmp_path / "s.sqlite"
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE files (id TEXT PRIMARY KEY, name TEXT, path TEXT, format TEXT, url TEXT, "
        "modified TEXT, settings TEXT, status TEXT, detail TEXT, scanned_at TEXT, facts TEXT);"
        "CREATE TABLE baseline (id TEXT PRIMARY KEY, path TEXT, facts TEXT);"
        "CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT);"
        "CREATE TABLE reports (id TEXT PRIMARY KEY);"
        "INSERT INTO info VALUES ('account', 'a'); INSERT INTO reports VALUES ('r1');"
        "PRAGMA user_version = 2;"
    )
    db.close()
    for _ in range(2):
        s = Store(path, "a")
        assert s.reports() == {"r1"} and s.files() == []
        s.close()


def test_a_conflict_that_depends_on_where_a_folder_is_stops_the_check(google, capsys, home):
    """Only the scan knows that the folder with this ID is inside Reports."""
    one, _ = two_folders(google)
    google.add("first-of-the-pair", "Plan A", doc_json("One - two."), one)
    (home / "rules.toml").write_text(
        rule(allowed=["Arial", "Georgia"])
        + rule(path="Reports", forbidden=["Arial"])
        + rule(path="id:one", forbidden=["Georgia"]), "utf-8")  # fmt: skip
    code, said = run(capsys, "check", "--all")
    assert code == 2 and "leave no value" in said and "Reports/Plan A" in said


def test_an_id_that_rules_out_everything_is_refused_when_read():
    with pytest.raises(RulesError, match="leave no value"):
        parse_rules(rule(allowed=["Arial"]) + rule(path="id:one", forbidden=["Arial"]))


# --- 8. a benchmark for every kind of rule. Writing it found two more defects ---


def test_a_color_behind_word_text_is_seen_however_it_was_put_there(tmp_path):
    """Google Docs exports a highlight as shading, which was not read."""
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    from drivenorm.readers.local import read_path

    d = docx.Document()
    for fill in ("00B050", "auto"):
        run_ = d.add_paragraph().add_run("Text")
        shade = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{fill}"/>')
        run_._r.get_or_add_rPr().append(shade)
    d.save(tmp_path / "a.docx")
    counts = read_path(tmp_path / "a.docx", 100).counts["highlight color"]
    assert counts == {"#00b050": 4}


def test_a_double_space_does_not_hide_the_rest_of_a_name():
    from drivenorm.text import scan_name

    facts = FileFacts("1", "Trip:  Map  #3", "doc", "Google Doc")
    scan_name(facts)
    assert facts.counts["name style"] == {"Category: Title #1": 1}
    assert facts.counts["name spacing"] == {"extra spaces": 1}


def test_the_advice_follows_from_all_rules_together():
    """Two fonts are allowed, one of them not here. What is left is no open question."""
    rules = parse_rules(rule(allowed=["Arial", "Lora"]) + rule(path="T", forbidden=["Arial"]))
    (found,) = audit_of([make(1, font="Arial")], rules).findings[:1]
    assert found.wanted == ("Lora",) and found.advice == "Use Lora"
