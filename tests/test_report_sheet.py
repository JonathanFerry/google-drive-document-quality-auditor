"""The Sheet of ``check --sheet``: two short tabs to read, and everything else out of sight."""

from __future__ import annotations

import docx
import pytest

from drivenorm import report
from drivenorm.report import COLUMNS, COVERAGE_COLUMNS, FILE_COLUMNS
from tests.support import FakeGoogle, doc_json, http_error, run, sign_in, tidy_drive


@pytest.fixture
def google(tmp_path, monkeypatch):
    return sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))


def sheet(google, capsys, code=0):
    got, said = run(capsys, "check", "--all", "--sheet")
    assert got == code, said
    (made,) = google.made
    return google.grids[made["id"]], google.tabs[made["id"]]


def test_two_tabs_can_be_seen_and_the_evidence_is_kept(google, capsys):
    google.change("document-number-003", doc_json("One\u2014two."))
    grids, tabs = sheet(google, capsys)
    assert list(grids) == [
        "FINDINGS", "FILES", "Findings details", "Files details", "Coverage", "About"]  # fmt: skip
    hidden = {r["updateSheetProperties"]["properties"]["sheetId"]
              for b in google.batches for r in b["requests"]
              if r.get("updateSheetProperties", {}).get("fields") == "hidden"}  # fmt: skip
    assert {t for t, n in tabs.items() if n not in hidden} == {"FINDINGS", "FILES"}
    assert grids["FINDINGS"][0] == ["File", "Issue", "Location", "Why flagged", "Suggested fix"]
    assert grids["FILES"][0] == ["File", "Findings", "Checked"]
    for tab, columns in (("Findings details", COLUMNS), ("Files details", FILE_COLUMNS),
                         ("Coverage", COVERAGE_COLUMNS)):  # fmt: skip
        assert grids[tab][0] == columns


def test_a_finding_reads_like_one_in_the_review(google, capsys):
    google.change("document-number-003", doc_json("One\u2014two\u2014three."))
    grids, _ = sheet(google, capsys)
    (row,) = grids["FINDINGS"][1:]
    assert row == [
        "Day #3", "Em dash in the text (2 times)",
        "First place: Paragraph 1: \u201cOne\u2014two\u2014three.\u201d",
        "Unusual here, which does not make it wrong: 13 of 13 comparable Google Docs (100%) mainly "
        "use hyphen; none use em dash", "Use hyphen, unless this is deliberate"]  # fmt: skip
    assert ["Day #3", "1", "Yes"] in grids["FILES"] and ["Day #4", "0", "Yes"] in grids["FILES"]


def test_no_technical_word_can_be_seen(google, capsys):
    google.change("document-number-003", doc_json("One\u2014two."))
    grids, _ = sheet(google, capsys)
    seen = " ".join(v for t in ("FINDINGS", "FILES") for r in grids[t] for v in r)
    for word in ("document-number-003", "2026-02-02T", "complete", "https://"):
        assert word not in seen
    assert any("document-number-003" in r for r in grids["Findings details"])


def test_there_is_nothing_to_decide_in_a_report(google, capsys):
    google.change("document-number-003", doc_json("One\u2014two."))
    grids, _ = sheet(google, capsys)
    assert not any("ecision" in v for t in ("FINDINGS", "FILES") for v in grids[t][0])
    kinds = {k for b in google.batches for r in b["requests"] for k in r}
    assert not kinds & {"setDataValidation", "addProtectedRange"}
    assert "dataValidation" not in str(google.batches)


def test_a_file_that_was_not_read_is_said_where_it_is_seen(google, capsys):
    run(capsys, "learn")
    google.change("document-number-003")
    google.fail["doc", "document-number-003"] = http_error(403, "no")
    grids, _ = sheet(google, capsys, code=1)
    (row,) = [r for r in grids["FILES"] if r[0] == "Day #3"]
    assert row[1] == "0" and row[2].startswith("NO, it changed and could not be read")
    assert grids["FINDINGS"][1:] == []
    assert any(r[0] == "info" for r in grids["Findings details"])


def test_the_file_names_open_the_files(google, capsys):
    google.change("document-number-003", doc_json("One\u2014two."))
    _, tabs = sheet(google, capsys)
    linked = {}
    for request in (r["updateCells"] for b in google.batches for r in b["requests"]
                    if "updateCells" in r):  # fmt: skip
        assert request["fields"] == "userEnteredFormat.textFormat.link"  # and no text
        linked[request["start"]["sheetId"]] = [
            r["values"][0]["userEnteredFormat"]["textFormat"]["link"]["uri"]
            for r in request["rows"]]  # fmt: skip
    assert linked[tabs["FINDINGS"]] == ["https://example.test/document-number-003"]
    assert len(linked[tabs["FILES"]]) == 14


def test_files_of_one_name_are_told_apart(google, capsys):
    google.add("another-day-three", "Day #3", doc_json("One - two."), google.folder("Old"))
    google.add("third-day-three-1", "Day #3", doc_json("One - two."), "folder-Old")
    grids, _ = sheet(google, capsys)
    names = [r[0] for r in grids["FILES"][1:] if r[0].startswith("Day #3")]
    assert sorted(names) == [
        "Day #3 (in Notes)", "Day #3 (in Old, file 1)", "Day #3 (in Old, file 2)"]  # fmt: skip


def test_marks_that_hide_or_turn_text_around_are_shown(google, capsys):
    google.add("odd-one-out-000", "Pay\u202egnp.exe\u200b", doc_json("One - two."))
    grids, _ = sheet(google, capsys)
    assert any(r[0] == "Pay\\u202egnp.exe\\u200b" for r in grids["FILES"])


def test_files_of_this_computer_say_so(google, capsys, tmp_path):
    (tmp_path / "home" / "rules.toml").write_text(
        '[[place]]\nname = "Plan*"\nfolder = "Notes"\n', "utf-8")  # fmt: skip
    run(capsys, "learn")
    files = [tmp_path / "a" / "Plan.docx", tmp_path / "b" / "Plan.docx"]
    for n, path in enumerate(files):
        path.parent.mkdir()
        made = docx.Document()
        made.add_paragraph(f"Text {n}")
        made.save(path)
    run(capsys, "check", *files, "--sheet")
    grids = google.grids[google.made[0]["id"]]
    where = [r[2] for r in grids["FINDINGS"] if r[1].startswith("Folder") or "not in your" in r[2]]
    assert where == ["Folder: not in your Drive yet"] * 2, grids["FINDINGS"]
    assert {r[0] for r in grids["FILES"][1:]} == {
        "Plan.docx (in this computer, file 1)", "Plan.docx (in this computer, file 2)"}  # fmt: skip


def test_a_folder_that_a_rule_names_by_its_id_is_said_by_its_name(google, capsys, tmp_path):
    google.folder("Plans")
    google.add("a-plan-of-some-kind", "In plans", doc_json("One - two."), "folder-Plans")
    google.add("another-plan-elsewh", "Plan 1", doc_json("One - two."))
    (tmp_path / "home" / "rules.toml").write_text(
        '[[place]]\nname = "Plan 1"\nfolder = "id:folder-Plans"\n', "utf-8")  # fmt: skip
    grids, _ = sheet(google, capsys)
    (row,) = [r for r in grids["FINDINGS"] if r[0] == "Plan 1"]
    assert row[4] == "Put it in Plans"
    assert not any("folder-Plans" in v for r in grids["FINDINGS"] for v in r)


def test_a_cell_is_never_longer_than_google_takes():
    assert len(report._cell("x" * 60_000)) < 50_000 and report._cell("x" * 30_000) == "x" * 30_000
