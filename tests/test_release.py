"""Nothing is published before every required job has passed on exactly that commit. 0.5.0 was
published while two jobs on main were still running."""

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import release

ROOT = Path(__file__).parent.parent
SHA, OTHER = "a" * 40, "b" * 40
LOG = "# Changelog\n\n## 9.9.9 - 2026-12-28\n\n- [More](docs/a.md)\n\n## 9.9.8 - 2026-12-27\n"


@pytest.fixture
def github(monkeypatch):
    """What GitHub and git answer, and what was asked of them."""

    passed = {"status": "completed", "conclusion": "success", "head_sha": SHA}
    run = passed | {"id": 7, "run_number": 5}
    hub = SimpleNamespace(main=SHA, tagged=SHA, tags=[], asked=[], published=[], run=run,
                          runs=[run], jobs=[passed | {"name": n} for n in release.REQUIRED],
                          total=None, broken="")  # fmt: skip

    def answer(command, input="", **_):
        said = " ".join(command)
        hub.asked.append(said)
        if hub.broken and hub.broken in said:
            return subprocess.CompletedProcess(command, 1, "", "no answer")
        if command[:3] == ("gh", "release", "create"):
            hub.published.append((command, input))
            out = ""
        elif command[0] == "git":
            out = LOG if "CHANGELOG" in said else '[project]\nversion = "9.9.9"\n'
        elif "heads/main" in said:
            out = json.dumps({"object": {"sha": hub.main}})
        elif "matching-refs" in said:
            out = json.dumps([{"ref": t} for t in hub.tags])
        elif "git/ref/tags" in said:
            out = json.dumps({"object": {"sha": hub.tagged}})
        elif "/jobs?" in said:
            total = len(hub.jobs) if hub.total is None else hub.total
            out = json.dumps({"total_count": total, "jobs": hub.jobs})
        else:
            assert f"tests.yml/runs?head_sha={SHA}&branch=main&event=push" in said
            out = json.dumps({"workflow_runs": hub.runs})
        return subprocess.CompletedProcess(command, 0, out, "")

    monkeypatch.setattr(subprocess, "run", answer)
    return hub


def test_a_commit_that_passed_everything_is_published_as_it_is(github, capsys):
    assert release.main([SHA]) == 0 and not github.published  # only looked
    assert release.main([SHA, "--publish"]) == 0
    ((command, notes),) = github.published
    assert command[command.index("--target") + 1] == SHA and "v9.9.9" in command
    assert notes == f"- [More](https://github.com/{release.REPO}/blob/v9.9.9/docs/a.md)\n"
    assert "Published" in capsys.readouterr().out


def test_what_happened_with_0_5_0_is_refused(github, capsys):
    """The run was going on, and three of its jobs had no result yet."""
    github.runs = [github.run | {"status": "in_progress", "conclusion": None}]
    for job in github.jobs[2:5]:
        job.update(status="in_progress", conclusion=None)
    assert release.main([SHA, "--publish"]) == 1 and not github.published
    assert "in_progress, no result" in capsys.readouterr().err


@pytest.mark.parametrize("name", release.REQUIRED)
@pytest.mark.parametrize("state", [
    ("in_progress", None), ("queued", None), ("completed", "failure"), ("completed", "cancelled"),
    ("completed", "skipped"), ("completed", "timed_out"), ("completed", "neutral"), None,
])  # fmt: skip
def test_each_job_counts_even_if_the_run_is_called_a_success(github, name, state):
    (job,) = [j for j in github.jobs if j["name"] == name]
    if state is None:
        github.jobs.remove(job)
    else:
        job["status"], job["conclusion"] = state
    assert release.main([SHA, "--publish"]) == 1 and not github.published


WRONG = {
    "no run": lambda h: setattr(h, "runs", []),
    "a newer run is not finished": lambda h: h.__setattr__("runs", [
        h.run, h.run | {"run_number": 6, "status": "queued", "conclusion": None}]),
    "a newer run failed": lambda h: setattr(h, "runs", [
        h.run | {"run_number": 6, "conclusion": "failure"}, h.run]),
    "the run of another commit": lambda h: setattr(h, "runs", [h.run | {"head_sha": OTHER}]),
    "a job of another commit": lambda h: h.jobs[3].update(head_sha=OTHER),
    "only part of the jobs": lambda h: setattr(h, "total", 120),
    "a job is there twice": lambda h: h.jobs.append(dict(h.jobs[0])),
    "main went on": lambda h: setattr(h, "main", OTHER),
    "the version exists": lambda h: setattr(h, "tags", ["refs/tags/v9.9.9"]),
    "no answer about the run": lambda h: setattr(h, "broken", "/runs?"),
    "no answer about the jobs": lambda h: setattr(h, "broken", "/jobs?"),
    "no answer about main": lambda h: setattr(h, "broken", "heads/main"),
    "not in this copy": lambda h: setattr(h, "broken", "pyproject.toml"),
}  # fmt: skip


@pytest.mark.parametrize("why", WRONG)
def test_anything_unclear_stops_it(github, capsys, why):
    WRONG[why](github)
    assert release.main([SHA, "--publish"]) == 1 and not github.published
    assert capsys.readouterr().err.startswith("Stopped: ")


@pytest.mark.parametrize("commit", ["main", SHA[:12], "v9.9.9", ""])
def test_only_a_full_commit_id_will_do(github, commit):
    assert release.main([commit, "--publish"]) == 1 and not github.asked


def test_a_version_that_is_a_prefix_of_another_is_no_problem(github):
    github.tags = ["refs/tags/v9.9.90"]
    assert release.main([SHA]) == 0


def test_a_tag_on_another_commit_is_said(github, capsys):
    github.tagged = OTHER
    assert release.main([SHA, "--publish"]) == 1
    assert "NOT this commit" in capsys.readouterr().err


def test_the_required_jobs_are_all_jobs_of_ci():
    """Whoever adds a job or a platform has to add it to the gate."""
    said = (ROOT / ".github/workflows/tests.yml").read_text("utf-8")
    jobs = said[said.index("\njobs:\n") :]
    names = re.findall(r"^  ([\w-]+):$", jobs, re.M)
    names.remove("test")
    versions = re.findall(r'"([\d.]+)"', re.search(r"python-version: \[(.*)\]", jobs)[1])
    (system,) = re.findall(r"os: \[([\w-]+)\]", jobs)
    names += [f"test ({system}, {v})" for v in versions]
    more = re.findall(r'- os: ([\w-]+)\n\s+python-version: "([\d.]+)"', jobs)
    names += [f"test ({o}, {v})" for o, v in more]
    assert sorted(names) == sorted(release.REQUIRED)
