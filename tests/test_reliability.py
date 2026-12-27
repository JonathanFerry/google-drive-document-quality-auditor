"""What happens when Google, the disk, the clock or the person gets in the way."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import sys

import pytest
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.errors import HttpError
from oauthlib.oauth2 import AccessDeniedError

from drivenorm import cli, drive, files, publish, store
from drivenorm.drive import ConnectionLost, DriveError, execute
from drivenorm.facts import FileFacts
from drivenorm.store import Store, StoreError
from tests.support import (
    DOCX,
    SHEET,
    FakeGoogle,
    Request,
    committed,
    doc_json,
    http_error,
    run,
    sign_in,
    tidy_drive,
)

FILE = "document-number-003"
QUOTA = "rateLimitExceeded"


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def google(monkeypatch, home):
    return sign_in(monkeypatch, home, tidy_drive(FakeGoogle()))


def database(home):
    (path,) = home.glob("accounts/*/drive.sqlite")
    return path


class Failing:
    """A request that gives these answers in turn and counts how often it was sent."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), 0

    def execute(self, **_):
        self.sent += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer


# --- one request --------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "tries", "raised"),
    [
        (http_error(500), 5, "HttpError"),
        (http_error(503), 5, "HttpError"),
        (http_error(429), 10, "DriveError"),
        (http_error(403, QUOTA), 10, "DriveError"),
        (http_error(403, "insufficientFilePermissions"), 1, "HttpError"),
        (http_error(404), 1, "HttpError"),
        (http_error(400), 1, "HttpError"),
        (http_error(401), 1, "DriveError"),
        (http_error(403, "accessNotConfigured"), 1, "DriveError"),
        (http_error(403, "storageQuotaExceeded"), 1, "StorageFull"),
        (http_error(403, "dailyLimitExceeded"), 1, "DriveError"),
        (RefreshError("revoked"), 1, "DriveError"),
        (TimeoutError(), 7, "ConnectionLost"),
        (ConnectionResetError(), 7, "ConnectionLost"),
        (TransportError("no route"), 7, "ConnectionLost"),
    ],
)
def test_what_is_tried_again_and_how_often(error, tries, raised):
    request, waits = Failing(error), []
    with pytest.raises((HttpError, DriveError)) as caught:
        execute(request, waits.append)
    assert (type(caught.value).__name__, request.sent) == (raised, tries)
    assert len(waits) == tries - 1
    assert all(w <= 75 for w in waits)


def test_waits_grow_and_respect_what_google_asks_for():
    waits = []
    busy = http_error(429, **{"retry-after": "30"})
    assert execute(Failing(busy, http_error(503), http_error(503), "ok"), waits.append) == "ok"
    assert waits[0] == 30
    assert waits[1] < waits[2] * 1.7


def test_a_request_that_must_not_run_twice_is_sent_once():
    for error in (http_error(500), TimeoutError()):
        request = Failing(error)
        with pytest.raises((HttpError, ConnectionLost)):
            execute(request, lambda _: None, once=True)
        assert request.sent == 1
    # Too many requests is a clear no: nothing was carried out, so asking again is safe.
    assert execute(Failing(http_error(429), "ok"), lambda _: None, once=True) == "ok"


# --- a scan ---------------------------------------------------------------------


def test_an_error_that_every_file_would_meet_stops_the_scan_and_the_next_goes_on(google, capsys):
    google.fail["doc", FILE] = [http_error(401)]
    code, said = run(capsys, "learn")
    assert code == 2 and "login" in said and "Traceback" not in said
    read = len(google.reads("doc"))
    code, said = run(capsys, "learn")
    assert code == 0 and "Baseline of 14 files" in said
    assert len(google.reads("doc")) < read + 14  # what was read before was kept


def test_ctrl_c_keeps_what_was_read(google, capsys):
    google.fail["doc", FILE] = [KeyboardInterrupt()]
    code, said = run(capsys, "learn")
    assert code == 130 and "goes on from here" in said
    assert run(capsys, "learn")[0] == 0


def test_a_first_baseline_with_gaps_says_so(google, capsys):
    google.fail["doc", FILE] = http_error(403, "cannotDownload")
    code, said = run(capsys, "learn", "--allow-incomplete")
    assert code == 1 and "incomplete: 1 files could not be read" in said
    code, said = run(capsys, "check", "--all")
    assert code == 1 and "INCOMPLETE" in said and "baseline misses 1" in said


def test_two_scans_do_not_run_at_the_same_time(google, home, capsys):
    run(capsys, "learn")
    account = database(home).parent.name
    other = Store(database(home), account)
    with other.scanning():
        code, said = run(capsys, "check", "--all")
    assert code == 2 and "still running" in said
    other.close()
    assert run(capsys, "check", "--all")[0] == 0


def test_a_moved_and_a_deleted_file(google, capsys):
    run(capsys, "learn")
    del google.metas["document-number-000"]
    google.metas[FILE]["parents"] = ["root"]  # moving does not change the time
    code, said = run(capsys, "check", "--all")
    assert code == 0 and "13 files in your Drive, 1 new or changed" in said
    assert "location: the top of the Drive" in said


def test_other_file_types_are_counted_not_hidden(google, capsys):
    google.add("photo-with-a-long-id", "Photo", None, mime="image/png")
    assert "1 of other types" in run(capsys, "check", "--all")[1]


def test_part_of_a_file_list_is_not_taken_for_all_of_it(google, capsys, monkeypatch):
    monkeypatch.setattr(google, "_list", lambda **_: Request({"files": [], "incompleteSearch": 1}))
    code, said = run(capsys, "learn")
    assert code == 2 and "only part of the file list" in said


# --- files on disk --------------------------------------------------------------


def test_a_failed_write_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "new" / "folder" / "rules.toml"
    files.write_private(path, "old")

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files.os, "fsync", full)
    with pytest.raises(OSError, match="No space"):
        files.write_private(path, "new")
    assert path.read_text("utf-8") == "old"
    assert [p.name for p in path.parent.iterdir()] == ["rules.toml"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permissions")
def test_everything_saved_is_for_the_owner_only(google, home, capsys, tmp_path):
    out = tmp_path / "r.csv"
    os.chmod(home, 0o700)
    run(capsys, "check", "--all", "--csv", out, "--json", tmp_path / "r.json")
    saved = [out, tmp_path / "r.json", database(home), home / "token.json"]
    assert {stat.S_IMODE(p.stat().st_mode) for p in saved} == {0o600}
    folders = [database(home).parent, database(home).parent.parent]
    assert {stat.S_IMODE(p.stat().st_mode) for p in folders} == {0o700}


def test_a_place_that_cannot_be_written_to_is_said_plainly(google, capsys, tmp_path):
    code, said = run(capsys, "check", "--all", "--csv", tmp_path)
    assert code == 2 and "Traceback" not in said and str(tmp_path) in said


def test_a_rules_file_in_another_encoding(tmp_path, home, monkeypatch, capsys):
    monkeypatch.setenv("DRIVENORM_HOME", str(home))
    listed = tmp_path / "mine.txt"
    listed.write_bytes("Remove café".encode("latin-1"))
    assert run(capsys, "rules", listed) == (2, "drivenorm: That file is not a text file in UTF-8\n")
    listed.write_text("Remove [TBD]", "utf-8-sig")  # Notepad adds a mark in front
    assert run(capsys, "rules", listed)[0] == 0


# --- the store ------------------------------------------------------------------


def doc(n, **more):
    return FileFacts(f"f{n}", f"F{n}", "doc", "Google Doc", path=f"F{n}", modified="1", **more)


def test_facts_survive_storage_exactly(tmp_path):
    db = Store(tmp_path / "d.sqlite", "a")
    facts = doc(1, notes=["half"])
    facts.add("dash", "em dash", 2, where="p1", snippet="a\u2014b")
    db.save(facts, 5000)
    (saved,) = db.files()
    assert (saved.facts, saved.status, saved.detail) == (facts, "partial", "half")
    assert db.baseline_info() is None
    info = db.record_baseline()
    assert db.learned()[1] == [facts]
    assert db.record_baseline().baseline_id == info.baseline_id
    db.close()


def test_a_baseline_is_replaced_as_a_whole_or_not_at_all(tmp_path, monkeypatch):
    db = Store(tmp_path / "d.sqlite", "a")
    db.save(doc(1), 5000)
    old = db.record_baseline()
    db.save(doc(2), 5000)

    def crash(*_, **__):
        raise RuntimeError("power cut")

    monkeypatch.setattr(store, "BaselineInfo", crash)  # after the rows, before the label
    with pytest.raises(RuntimeError):
        db.record_baseline()
    monkeypatch.undo()
    db.close()
    db = Store(tmp_path / "d.sqlite", "a")
    assert [f.file_id for f in db.learned()[1]] == ["f1"]
    assert db.baseline_info() == old
    db.close()


def test_a_damaged_newer_or_foreign_store_is_refused(tmp_path):
    path = tmp_path / "d.sqlite"
    path.write_bytes(b"this is not a database, but it is long enough to look like one" * 20)
    with pytest.raises(StoreError, match="damaged"):
        Store(path, "a")
    path.unlink()
    Store(path, "a").close()
    with pytest.raises(StoreError, match="another Google account"):
        Store(path, "b")
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(StoreError, match="another version"):
        Store(path, "a")


def test_a_store_with_damaged_pages_is_refused(tmp_path):
    path = tmp_path / "d.sqlite"
    db = Store(path, "a")
    for n in range(200):
        db.save(doc(n, notes=["x" * 200]), 5000)
    db.close()
    data = bytearray(path.read_bytes())
    data[4096 * 3 : 4096 * 8] = b"\xff" * 4096 * 5
    path.write_bytes(data)
    with pytest.raises(StoreError, match="damaged"):
        Store(path, "a")


# --- the report -------------------------------------------------------------------


def one_report(google):
    (made,) = google.made
    return made


@pytest.mark.parametrize("call", ["batch", "clear", "values", "values get", "update"])
@pytest.mark.parametrize("error", [http_error(500), committed(TimeoutError())])
def test_a_hiccup_in_any_step_still_gives_one_whole_report(google, capsys, call, error):
    google.fail[call, "*"] = [error]
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 0 and "Saved https://" in said
    made = one_report(google)
    assert "INCOMPLETE" not in made["name"]
    assert set(google.grids[made["id"]]) == {
        "FINDINGS",
        "FILES",
        "Findings details",
        "Files details",
        "Coverage",
        "About",
    }
    assert len(google.grids[made["id"]]["FILES"]) == 15


@pytest.mark.parametrize("call", ["batch", "clear", "values", "values get", "update"])
def test_a_step_that_keeps_failing_leaves_a_report_that_says_so(google, capsys, call):
    google.fail[call, "*"] = http_error(403, "no")
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 2 and "Run the same check again" in said
    assert one_report(google)["name"].startswith("INCOMPLETE")
    del google.fail[call, "*"]
    assert run(capsys, "check", "--all", "--sheet")[0] == 0
    assert "INCOMPLETE" not in one_report(google)["name"]


def test_rows_that_did_not_arrive_are_noticed(google, capsys, monkeypatch):
    monkeypatch.setattr(google, "_values_get", lambda **_: Request({"values": [["Level"]]}))
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 2 and "is not what was sent" in said
    assert one_report(google)["name"].startswith("INCOMPLETE")


def test_no_report_after_all_is_an_error(google, capsys):
    google.fail["create", ""] = http_error(503)
    code, said = run(capsys, "check", "--all", "--sheet")
    assert code == 2 and "did not make the report" in said
    assert google.made == [] and len(google.reads("create")) == publish.CREATE_ATTEMPTS


def test_a_refused_report_is_not_asked_for_again(google, capsys):
    google.fail["create", ""] = http_error(403, "no")
    assert run(capsys, "check", "--all", "--sheet")[0] == 3
    assert len(google.reads("create")) == 1


def test_a_copy_that_appears_late_is_found(google, capsys):
    """The search does not know the new file at once."""
    google.fail["create", ""] = [committed(TimeoutError())]
    real, asked = google._list, []

    def slow(q="", **more):
        if "properties has" in q:
            asked.append(q)
            if len(asked) in (2, 3):
                return Request({"files": []})
        return real(q=q, **more)

    google._list = slow
    assert run(capsys, "check", "--all", "--sheet")[0] == 0
    assert len(google.made) == 1 and len(asked) == 4


# --- signing in -------------------------------------------------------------------


class Credentials:
    granted_scopes = drive.SCOPES
    valid = True

    def to_json(self):
        return json.dumps({"token": "made-up", "scopes": drive.SCOPES})


def flow(monkeypatch, result):
    def run_local_server(port):
        if isinstance(result, BaseException):
            raise result
        return result

    made = type("Flow", (), {"run_local_server": staticmethod(run_local_server)})
    monkeypatch.setattr(drive.InstalledAppFlow, "from_client_secrets_file", lambda *_: made)


def test_login_saves_a_private_token(tmp_path, monkeypatch, capsys, home):
    monkeypatch.setenv("DRIVENORM_HOME", str(home))
    client = tmp_path / "client.json"
    client.write_text("{}", "utf-8")
    flow(monkeypatch, Credentials())
    assert run(capsys, "login", client) == (0, "Signed in. Next: drivenorm learn\n")
    assert drive.token_account(home / "token.json") == ""


@pytest.mark.parametrize(
    ("result", "said"),
    [
        (Warning("Scope has changed"), "Tick both boxes"),
        (AccessDeniedError(), "not finished"),
        (type("Fewer", (Credentials,), {"granted_scopes": drive.SCOPES[:1]})(), "Tick both boxes"),
    ],
)
def test_a_login_that_went_wrong_saves_nothing(tmp_path, monkeypatch, result, said):
    flow(monkeypatch, result)
    with pytest.raises(DriveError, match=said):
        drive.login(tmp_path / "client.json", tmp_path / "token.json")
    assert not (tmp_path / "token.json").exists()


def test_a_wrong_client_file(tmp_path, capsys, monkeypatch, home):
    monkeypatch.setenv("DRIVENORM_HOME", str(home))
    client = tmp_path / "client.json"
    client.write_text('{"type": "service_account"}', "utf-8")
    code, said = run(capsys, "login", client)
    assert code == 2 and "not an OAuth client file" in said


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("{", "damaged"),
        ("[]", "damaged"),
        ("{}", "damaged"),
        (json.dumps({"scopes": ["https://www.googleapis.com/auth/drive"]}), "other permissions"),
    ],
)
def test_a_token_that_is_damaged_or_allows_more_is_refused(tmp_path, text, said):
    path = tmp_path / "token.json"
    path.write_text(text, "utf-8")
    with pytest.raises(DriveError, match=said):
        drive.read_token(path)


def test_an_expired_sign_in_is_renewed_and_keeps_its_account(tmp_path, monkeypatch):
    path = tmp_path / "token.json"
    old = {"token": "old", "refresh_token": "r", "client_id": "c", "client_secret": "s",
           "scopes": drive.SCOPES, "expiry": "2020-01-01T00:00:00Z",
           drive.ACCOUNT_KEY: "abc"}  # fmt: skip
    path.write_text(json.dumps(old), "utf-8")
    monkeypatch.setattr(drive.Credentials, "refresh", lambda self, _: setattr(self, "token", "new"))
    drive.load_credentials(path)
    assert json.loads(path.read_text("utf-8"))["token"] == "new"
    assert drive.token_account(path) == "abc"

    for error, kind in ((RefreshError("gone"), DriveError), (TransportError(), ConnectionLost)):

        def refuse(self, _, error=error):
            raise error

        path.write_text(json.dumps(old), "utf-8")
        monkeypatch.setattr(drive.Credentials, "refresh", refuse)
        with pytest.raises(kind):
            drive.load_credentials(path)


def test_a_token_that_changed_hands_is_refused(google, home, capsys):
    assert run(capsys, "learn")[0] == 0
    google.account = "someone-else"
    code, said = run(capsys, "check", "--all")
    assert code == 2 and "changed accounts" in said


# --- links --------------------------------------------------------------------------


def test_links_to_what_cannot_be_checked(google, capsys):
    run(capsys, "learn")
    google.add("a-file-in-the-trash", "Old", doc_json("x"), trashed=True)
    google.add("a-photo-with-a-long-id", "Photo", None, mime="image/png")
    for target, said in (
        ("a-file-in-the-trash", "in the trash"),
        ("a-photo-with-a-long-id", "not a Google or Office document"),
        ("folder-Notes-does-not-exist", "No file with the ID"),
    ):
        code, out = run(capsys, "check", target)
        assert code == 2 and said in out
    google.metas["folder-with-a-long-id"] = google.metas["folder-Notes"]
    assert "--folder" in run(capsys, "check", "folder-with-a-long-id")[1]


def test_a_link_that_cannot_be_read_is_reported_as_not_checked(google, capsys):
    run(capsys, "learn")
    google.fail["doc", FILE] = http_error(500)
    code, said = run(capsys, "check", FILE)
    assert code == 1 and "INCOMPLETE" in said and "Google answered 500" in said


def test_a_file_in_someone_elses_folder(google, capsys):
    google.add("lost-parent-document", "Lost", doc_json("x"), parent="folder-i-cannot-see")
    assert run(capsys, "learn")[0] == 0


def test_a_big_office_file_is_not_downloaded(google, capsys):
    google.add("huge-word-document", "Huge.docx", b"", mime=DOCX, size=str(drive.MAX_BYTES + 1))
    code, said = run(capsys, "learn")
    assert code == 1 and "larger than 50 MB" in said
    assert google.reads("media") == []


def test_an_answer_that_is_too_large_counts_as_not_read(google, capsys):
    google.fail["doc", FILE] = drive.DecodeLimitError("too big", {}, b"")
    code, said = run(capsys, "learn")
    assert code == 1 and "answer is too large" in said


# --- big spreadsheets ------------------------------------------------------------------


def book(rows, columns, title="Big"):
    grid = {"rowCount": rows, "columnCount": columns}
    return {"sheets": [{"properties": {"title": title, "gridProperties": grid}}]}


def test_a_big_tab_is_read_in_parts_that_fit_together(google, capsys, monkeypatch):
    monkeypatch.setattr(drive, "MAX_CELLS_AT_ONCE", 20)
    values = [{"values": [{"formattedValue": f"r{n}"}]} for n in range(25)]
    values[11] = {}
    google.add("a-long-spreadsheet", "S", (book(25, 2), {"Big": {"rowData": values}}), mime=SHEET)
    api = drive.Drive(google, google, google, google)
    facts = api.read({"id": "a-long-spreadsheet", "name": "S", "path": "S", "mimeType": SHEET})
    assert facts.counts["font"] == {"Arial": 24}
    assert facts.notes == []
    assert facts.counts["unused grid"] == {"empty columns": 1}  # so the last row is in place
    assert len(google.reads("book")) == 4


def test_a_spreadsheet_beyond_the_limit_says_what_was_left_out():
    limit = drive.MAX_CELLS_PER_FILE
    sheets = book(limit, 2, "A")["sheets"] + book(10, 1, "B")["sheets"]
    batches, tabs = drive.plan_reads({"sheets": sheets}, max_rows=limit)
    assert tabs["A"]["rowsRead"] == limit // 2 and tabs["B"]["rowsRead"] == 0
    cells = [re.findall(r"!(\d+):(\d+)", " ".join(b)) for b in batches]
    assert max(sum(2 * (int(b) - int(a) + 1) for a, b in c) for c in cells) <= 100_000


def test_module_entry_point(capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["drivenorm", "features"])
    assert cli.main() == 0
