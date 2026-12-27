"""Nothing private gets into the repository: what the guard finds, what git leaves out, and
where the program refuses to save."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from drivenorm.files import InRepository, outside_repositories
from scripts import leak_guard
from tests.support import FakeGoogle, run, sign_in, tidy_drive

ROOT = Path(__file__).parent.parent
FILE = "1aB3" + "x" * 29  # as long as the ID of a Google Doc
FOLDER = "0B7" + "yZ" * 12 + "y"
SHARED = "0AK" + "q7" * 7 + "PVA"[:2]
LONG = "1Qw9" + "e" * 40


def git(folder, *args):
    who = ("-c", "user.name=A", "-c", "user.email=a@example.com")
    done = subprocess.run(["git", *who, *args], cwd=folder, check=True, capture_output=True)
    return done.stdout.decode()


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("GOCSPX-" + "a" * 28, "Google client secret"),
        ("ya29." + "a" * 30, "Google sign-in token"),
        ("ghp_" + "a" * 36, "GitHub token"),
        ("/Users/" + "somebody/notes", "home folder"),
        ("C:\\\\Users\\\\" + "somebody", "home folder"),
        ("somebody" + "@" + "mail.net", "email address"),
        ("https://docs.google.com/document/d/" + "a" * 30, "link to a Google file"),
        ("https://drive.google.com/drive/folders/" + "a" * 30, "link to a Google file"),
        ("https://drive.google.com/drive/u/0/folders/" + "a" * 30, "link to a Google file"),
        ("https://drive.google.com/drive/mobile/folders/" + "a" * 30, "link to a Google file"),
        ("https://drive.google.com/open?id=" + "a" * 30, "link to a Google file"),
        ("https://drive.google.com/uc?export=view&id=" + "a" * 30, "link to a Google file"),
        ("https://www.googleapis.com/drive/v3/files/" + "a" * 30, "link to a Google file"),
        (f'"parent": "{FILE}"', "ID of a Google file"),
        (f"x,{LONG},y", "ID of a Google file"),
        (f"[{FOLDER}]", "ID of a Google file"),
        (f"[{SHARED}]", "ID of a Google file"),
        ("accounts/" + "0123456789abcdef", "folder of a Google account"),
        ("a,Finding ID," + "File ID,b", "table of a report"),
        ("a Secret Plan", "private word"),
    ],
)
def test_the_guard_finds(line, kind):
    assert leak_guard.problems("a.py", f"fine\n{line}\n".encode(), ["secret plan"]) == [(2, kind)]


@pytest.mark.parametrize("line", [
    "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",  # a hash
    "made-up-document-101", "https://docs.google.com/document/d/abcdefghijklmnopqrst/edit",
    "test_a_name_that_is_long_enough_for_an_id_1", "1" * 33, "secret planning", "a@example.com",
    "https://drive.google.com/drive/folders/ID",
])  # fmt: skip
def test_the_guard_lets_through(line):
    assert leak_guard.problems("a.py", line.encode(), ["secret plan"]) == []


def test_a_real_report_is_refused_whatever_it_is_called(tmp_path, monkeypatch, capsys):
    """Even in the folder of the benchmark results, and without the list of private words."""
    sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))
    out = tmp_path / "x.json", tmp_path / "x.csv"
    assert run(capsys, "check", "--all", "--json", out[0], "--csv", out[1])[0] == 0
    name = "benchmark/results/numbers.json"
    assert leak_guard.problems(name, out[0].read_bytes(), [])
    assert leak_guard.problems("docs/numbers.md", out[1].read_bytes(), [])


def test_a_snapshot_of_a_drive_and_a_sign_in_are_refused():
    snapshot = {"one": {"name": "A", "parents": ["b"], "webViewLink": "c"}}
    for data in (snapshot, [{"refresh_token": "x"}], {"a": [{"deep": {"driveId": 1}}]}):
        found = leak_guard.problems("benchmark/results/a.json", json.dumps(data).encode(), [])
        assert found == [(0, "data about the files of a Drive")]


@pytest.mark.parametrize("name", [
    "report.csv", "numbers.json", "docs/round1.json", "my list.txt", "examples/other.toml",
    "rules.toml", "benchmark/results/a.csv", "docs/images/screen.png", "tests/data/a.pdf",
    "drivenorm/notes.txt", "docs/a.html", "tests/data/deep/doc.docx", "a.lock.json",
])  # fmt: skip
def test_a_file_of_another_kind_or_place_does_not_belong(name):
    assert not leak_guard.BELONGS.fullmatch(name)
    if (ROOT / ".git").exists():
        asked = ["git", "check-ignore", "-q", "--no-index", name]
        kinds = (".csv", ".json", ".txt", ".toml", ".pdf", "deep/doc.docx")
        ignored = subprocess.run(asked, cwd=ROOT, check=False).returncode == 0
        assert ignored == name.endswith(kinds)


def test_the_files_of_this_repository_belong_and_are_not_ignored():
    if not (ROOT / ".git").exists():
        pytest.skip("not a checkout")
    names = git(ROOT, "ls-files").splitlines()
    assert names and all(leak_guard.BELONGS.fullmatch(n) for n in names)
    assert git(ROOT, "ls-files", "-c", "-i", "--exclude-standard") == ""


def office(comment=b"", **parts):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.comment = comment
        for name, said in parts.items():
            z.writestr(name.replace("__", "/").replace("_x", ".x"), said)
    return out.getvalue()


NAME = "tests/data/doc.docx"
WHO = [(0, "name of an author, or a title")]


def test_the_guard_looks_inside_the_office_files():
    data = (ROOT / NAME).read_bytes()
    assert leak_guard.problems(NAME, data, []) == []
    assert leak_guard.problems(NAME, data, ["bring a map"])
    assert leak_guard.problems("other.py", data, []) == [(0, "binary file")]
    assert leak_guard.problems(NAME, office(photo="x"), [])
    assert leak_guard.problems(NAME, b"", []) == [(0, "not an Office file")]


@pytest.mark.parametrize("part, said", [
    ("docProps__core_xml", '<a xmlns:dc="d"><dc:creator x="1">Some Person</dc:creator></a>'),
    ("docProps__core_xml", '<a xmlns:dc="d"><dc:title>Some Matter</dc:title></a>'),
    ("docProps__custom_xml", '<a><property name="Client">x</property></a>'),
    ("word__comments_xml", '<a xmlns:w="w"><w:comment w:author="Some Person"/></a>'),
    ("xl__comments1_xml", "<a><author>Some Person</author></a>"),
    ("ppt__commentAuthors_xml", '<a xmlns:p="p"><p:cmAuthor name="Some Person"/></a>'),
])  # fmt: skip
def test_the_guard_finds_who_made_an_office_file(part, said):
    assert leak_guard.problems(NAME, office(**{part: said}), []) == WHO


@pytest.mark.parametrize("data", [
    office(word__a_xml='<a xmlns:w="w"><w:p><w:t>Secret</w:t><w:t> Plan</w:t></w:p></a>'),
    office(word__a_xml="<a>Secret Plan</a>".encode("utf-16")),
    office(word__a_xml='<a b="Secret Plan"/>'), office(comment=b"x", word__a_xml="<a/>"),
    office(**{"Secret Plan_xml": "<a/>"}), b"Secret Plan" + office(word__a_xml="<a/>"),
    office(word__a_xml="<a><!-- Secret Plan --></a>"), office(word__a_xml="<a>"),
])  # fmt: skip
def test_there_is_no_place_to_hide_in_an_office_file(data):
    assert leak_guard.problems(NAME, data, ["secret plan"])


@pytest.mark.parametrize("text", [
    "a secret\nplan", "secret-plan", "secret_plan", "SECRET  PLAN", "secret&#32;plan",
    '{"a": "secret\\u0020plan"}',
])  # fmt: skip
def test_a_private_word_is_found_however_it_is_spelled(text):
    assert {k for _, k in leak_guard.problems("a.md", text.encode(), ["Secret Plan"])} == {
        "private word"
    }


def test_accents_and_other_encodings():
    for text in ("Pr\u00e9sum\u00e9 list", "Pre\u0301sume\u0301 list"):
        assert leak_guard.problems("a.md", text.encode(), ["pre\u0301sum\u00e9 list"])
    assert leak_guard.problems(
        "a.md", "Pr\u00e9sum\u00e9 list".encode("cp1252"), ["Pr\u00e9sum\u00e9 list"]
    )


@pytest.mark.parametrize("line", [
    "https%3A%2F%2Fdocs.google.com%2Fdocument%2Fd%2F" + FILE + "%2Fedit",
    "https:\\/\\/drive.google.com\\/drive\\/folders\\/" + "a" * 30,
    f"scan_{FILE}.json", f"scan-{FILE}", "/Users/" + "\u00e9lodie/a", "c:\\" + "Users\\somebody",
    "/Users/" + "runner-bob", '"Finding ID",' + '"File ID"',
])  # fmt: skip
def test_links_ids_and_folders_in_other_forms(line):
    assert leak_guard.problems("a.md", line.encode(), [])


@pytest.mark.parametrize("line", ["/Users/runner/work", "actions/checkout@v7.0.1", "a@1.2.3"])
def test_what_ci_and_versions_look_like_is_fine(line):
    assert leak_guard.problems("a.md", line.encode(), []) == []


@pytest.mark.parametrize("text", [
    '{"file_id": 1}\n{"file_id": 2}', 'So:\n```json\n{"webViewLink": "x"}\n```',
])  # fmt: skip
def test_parts_of_a_report_are_refused(text):
    assert leak_guard.problems("docs/a.md", text.encode(), [])


def test_json_that_is_too_deep_is_said():
    assert leak_guard.problems("a.json", b"[" * 200_000 + b"]" * 200_000, [])


def test_nothing_that_was_found_is_printed(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-q")
    words = tmp_path.with_name("words.txt")
    words.write_text("Secret Plan\nHidden Folder\n", "utf-8")
    monkeypatch.setenv("DRIVENORM_PRIVATE_WORDS", str(words))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Hidden Folder.py").write_text(f"x = '{FILE}'  # secret plan", "utf-8")
    git(tmp_path, "add", "-A")
    assert leak_guard.main([]) == 1
    said = capsys.readouterr().out
    assert "private word" in said and "ID of a Google file" in said and "3 problems" not in said
    assert not re.search(f"hidden|secret|{FILE}", said, re.I)


def test_what_is_staged_counts_and_not_only_what_is_on_the_disk(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-q")
    monkeypatch.setenv("DRIVENORM_PRIVATE_WORDS", str(tmp_path / "none"))
    (tmp_path / "docs").mkdir()
    monkeypatch.chdir(tmp_path / "docs")  # and from any folder
    (tmp_path / "NOTICE").write_text(FILE, "utf-8")
    git(tmp_path, "add", "-A")
    (tmp_path / "NOTICE").write_text("fine", "utf-8")
    assert leak_guard.main([]) == 1
    (tmp_path / "NOTICE").unlink()
    assert leak_guard.main([]) == 1
    git(tmp_path, "add", "-A")
    assert leak_guard.main([]) == 0
    assert "ID of a Google file" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_a_symbolic_link_does_not_belong(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-q")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "NOTICE").symlink_to(tmp_path.with_name("Secret Plan"))
    git(tmp_path, "add", "-A")
    assert leak_guard.main([]) == 1
    said = capsys.readouterr().out
    assert "1 symbolic links" in said and "Secret" not in said


def test_names_that_do_not_belong_are_never_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DRIVENORM_PRIVATE_WORDS", str(tmp_path / "none"))
    folder = tmp_path / "logs"
    folder.mkdir()
    (folder / "Acme merger budget.csv").write_text(FILE, "utf-8")
    assert leak_guard.main(["--folder", str(folder)]) == 1
    assert "Acme" not in capsys.readouterr().out


def test_a_file_is_checked_under_each_name_it_had(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-q")
    monkeypatch.setenv("DRIVENORM_PRIVATE_WORDS", str(tmp_path / "none"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs" / "images").mkdir(parents=True)
    drawing = '<svg><image href="x"/></svg>'
    for name in ("docs/a.md", "docs/images/a.svg"):
        (tmp_path / name).write_text(drawing, "utf-8")
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-qm", "fine")
    git(tmp_path, "notes", "add", "-m", "a note")
    (tmp_path / "docs/images/a.svg").unlink()
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "fine")
    assert leak_guard.main([]) == 0
    assert leak_guard.main(["--history"]) == 1
    said = capsys.readouterr().out
    assert "docs/images/a.svg, line 0: picture" in said and ": 1 problems" in said


def test_this_repository_passes(monkeypatch, capsys):
    """What CI asks as well. Without the list of private words, which only the owner has."""
    if not (ROOT / ".git").exists():
        pytest.skip("not a checkout")
    monkeypatch.setenv("DRIVENORM_PRIVATE_WORDS", str(ROOT / "none"))
    monkeypatch.chdir(ROOT)
    assert leak_guard.main([]) == 0, capsys.readouterr().out


def test_deleted_files_messages_and_tags_are_read(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-q")
    words = tmp_path.with_name("words.txt")
    words.write_text("Secret Plan\nHidden Folder\nOther Matter\n", "utf-8")
    monkeypatch.setenv("DRIVENORM_PRIVATE_WORDS", str(words))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "NOTICE").write_text("the secret plan", "utf-8")
    (tmp_path / "list.txt").write_text("fine", "utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "about the hidden folder")
    git(tmp_path, "tag", "-am", "about the other matter", "v1")
    (tmp_path / "list.txt").unlink()
    (tmp_path / "NOTICE").write_text("fine", "utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "fine")
    assert leak_guard.main([]) == 0
    capsys.readouterr()
    assert leak_guard.main(["--history"]) == 1
    said = capsys.readouterr().out
    assert "NOTICE, line 1: private word" in said
    assert re.search(r"commit \w{9}, line \d: private word", said)
    assert "names of branches and tags" in said
    assert "a kind of file that does not belong" in said and ": 4 problems" in said


def test_the_list_of_words_comes_from_the_scan_and_keeps_what_was_added(
    tmp_path, monkeypatch, capsys
):
    google = sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))
    from tests.support import doc_json

    google.add("one-more-document", "Plans for the Garden", doc_json("One - two."))
    google.add("another-document-1", "2025", doc_json("One - two."))
    monkeypatch.delenv("DRIVENORM_PRIVATE_WORDS", raising=False)
    run(capsys, "learn")
    place = leak_guard.words_file()
    assert place.parent == tmp_path / "home"
    place.write_text("my own word\n", "utf-8")
    assert leak_guard.main(["--words-from-scan"]) == 0
    words = leak_guard.read_words(place)
    assert "Plans for the Garden" in words and "my own word" in words and "2025" not in words
    assert "Garden" not in capsys.readouterr().out
    elsewhere = tmp_path / "elsewhere.txt"
    monkeypatch.setenv("DRIVENORM_PRIVATE_WORDS", str(elsewhere))
    assert leak_guard.main(["--words-from-scan"]) == 0
    assert "Plans for the Garden" in leak_guard.read_words(elsewhere)
    monkeypatch.setenv("DRIVENORM_HOME", str(tmp_path / "empty"))
    assert leak_guard.main(["--words-from-scan"]) == 1


# --- the program does not save in a repository ---


@pytest.fixture
def checkout(tmp_path):
    place = tmp_path / "code"
    (place / "sub").mkdir(parents=True)
    git(place, "init", "-q")
    return place


@pytest.mark.parametrize("option", ["--csv", "--json"])
@pytest.mark.parametrize("relative", [True, False])
def test_a_report_is_not_saved_in_a_checkout(
    checkout, tmp_path, monkeypatch, capsys, option, relative
):
    google = sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))
    monkeypatch.chdir(checkout / "sub")
    target = "out.dat" if relative else checkout / "sub" / "new" / "out.dat"
    code, said = run(capsys, "check", "--all", option, target)
    assert code == 2 and "inside the git repository" in said
    assert not google.calls and not list(checkout.glob("sub/*"))  # said before any reading


def test_scans_rules_and_sign_ins_are_not_kept_in_a_checkout(
    checkout, tmp_path, monkeypatch, capsys
):
    sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))
    monkeypatch.setenv("DRIVENORM_HOME", str(checkout / "data"))
    lines = tmp_path / "lines.txt"
    lines.write_text("Use Georgia in Docs\n", "utf-8")
    code, said = run(capsys, "rules", lines, "--save")
    assert code == 2 and "inside the git repository" in said
    assert not (checkout / "data").exists()


def test_nothing_is_asked_of_google_before_the_place_is_known_to_be_good(
    checkout, tmp_path, monkeypatch, capsys
):
    google = sign_in(monkeypatch, checkout / "home", tidy_drive(FakeGoogle()))
    for args in (["learn"], ["check", "--all"], ["login", tmp_path / "x.json"]):
        code, said = run(capsys, *args)
        assert code == 2 and "set DRIVENORM_HOME" in said
    assert not google.calls
    assert run(capsys, "features")[0] == 0


def test_a_tilde_is_the_home_folder(tmp_path, monkeypatch, capsys):
    sign_in(monkeypatch, tmp_path / "home", tidy_drive(FakeGoogle()))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert run(capsys, "check", "--all", "--json=~/x.json")[0] == 0
    assert (tmp_path / "x.json").is_file()


def test_a_home_folder_that_is_a_repository_still_works(checkout, monkeypatch):
    with pytest.raises(InRepository):
        outside_repositories(checkout / "a.csv")
    monkeypatch.setattr(Path, "home", lambda: checkout)
    outside_repositories(checkout / "a.csv")
    (checkout / "sub" / ".git").write_text("gitdir: elsewhere", "utf-8")  # a worktree
    with pytest.raises(InRepository):
        outside_repositories(checkout / "sub" / "a.csv")


def test_all_files_are_read_with_one_process(tmp_path, monkeypatch):
    """One for each file took more than a minute on a slow Windows computer."""
    git(tmp_path, "init", "-q")
    files = {f"file-{n}.txt": f"text {n}\n".encode() for n in range(20)} | {
        "empty.txt": b"", "no-end.txt": b"no line end", "bytes.bin": b"\0\r\n\xff\n\n",
        "looks-like-git.txt": b"0123456789012345678901234567890123456789 blob 5\nabcde\n",
        "the-same.txt": b"text 1\n"}  # fmt: skip
    for name, held in files.items():
        (tmp_path / name).write_bytes(held)
    git(tmp_path, "-c", "core.autocrlf=false", "add", ".")
    monkeypatch.chdir(tmp_path)
    started, real = [], leak_guard.subprocess.run

    def counted(args, **more):
        started.append(args)
        return real(args, **more)

    monkeypatch.setattr(leak_guard.subprocess, "run", counted)
    assert dict(leak_guard.tracked()) == files
    assert len(started) == 2  # the list of files, and what they hold


def test_a_version_that_git_cannot_give_is_not_passed_over(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q")
    (tmp_path / "a.txt").write_text("text", "utf-8")
    git(tmp_path, "add", ".")
    (held,) = [p for p in (tmp_path / ".git" / "objects").glob("??/*") if p.is_file()]
    held.chmod(0o600)
    held.unlink()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="git could not give version"):
        leak_guard.tracked()
