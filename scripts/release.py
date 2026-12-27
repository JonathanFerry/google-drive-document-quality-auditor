"""Publish a release, and only of a commit that passed every required job of CI.

    python scripts/release.py COMMIT             # look whether it may be released
    python scripts/release.py COMMIT --publish   # look once more, then publish

COMMIT is the full ID of the last commit on main. What counts is what GitHub says about the
newest run of tests.yml for exactly this commit on main: every job in REQUIRED has to be there
once, finished and successful. A job that runs, waits, was skipped or cancelled, or is missing
stops the release, and so does any error on the way. There is no option to skip this.

Needs the gh program with a sign-in that may publish (GH_TOKEN, or gh auth login).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from typing import Any

REPO = "JonathanFerry/google-drive-document-quality-auditor"
WORKFLOW = "tests.yml"
# As GitHub names them. A test compares this with the workflow.
REQUIRED = (
    "test (ubuntu-latest, 3.11)",
    "test (ubuntu-latest, 3.12)",
    "test (ubuntu-latest, 3.13)",
    "test (ubuntu-latest, 3.14)",
    "test (macos-latest, 3.13)",
    "test (windows-latest, 3.12)",
    "quality",
    "lowest-versions",
    "package",
)


class Refused(Exception):
    """This must not be released, or not yet."""


def run(*command: str, said: str = "") -> str:
    """What a program answers. Anything but success is an exception."""
    done = subprocess.run(command, input=said, capture_output=True, encoding="utf-8", check=False)
    if done.returncode:
        raise Refused(f"{' '.join(command[:3])} failed: {done.stderr.strip()[:300]}")
    return done.stdout


def ask(path: str) -> Any:
    return json.loads(run("gh", "api", f"repos/{REPO}/{path}"))


def check_ci(commit: str) -> int:
    """The number of the run in which everything passed."""
    found = ask(f"actions/workflows/{WORKFLOW}/runs?head_sha={commit}&branch=main&event=push"
                "&per_page=100")["workflow_runs"]  # fmt: skip
    if not found:
        raise Refused("CI did not run on this commit on main")
    newest = max(found, key=lambda r: r["run_number"])
    if newest["head_sha"] != commit:
        raise Refused("GitHub answered with the run of another commit")
    if (newest["status"], newest["conclusion"]) != ("completed", "success"):
        raise Refused(f"CI is not green: {newest['status']}, {newest['conclusion'] or 'no result'}")
    answer = ask(f"actions/runs/{newest['id']}/jobs?filter=latest&per_page=100")
    jobs = answer["jobs"]
    if answer["total_count"] != len(jobs):
        raise Refused("GitHub returned only part of the jobs")
    names = [j["name"] for j in jobs]
    wrong = [f"{name}: {names.count(name)} times" for name in REQUIRED if names.count(name) != 1]
    wrong += [
        f"{j['name']}: {j['status']}, {j['conclusion'] or 'no result'}"
        for j in jobs
        if (j["status"], j["conclusion"], j["head_sha"]) != ("completed", "success", commit)
    ]
    if wrong:
        raise Refused("not every required job passed: " + "; ".join(wrong))
    return int(newest["id"])


def check(commit: str) -> tuple[str, str]:
    """(version, notes) of a commit that may be released."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise Refused("give the full ID of the commit, 40 characters")
    if ask("git/ref/heads/main")["object"]["sha"] != commit:
        raise Refused("this is not the last commit on main")
    version = tomllib.loads(run("git", "show", f"{commit}:pyproject.toml"))["project"]["version"]
    if any(r["ref"] == f"refs/tags/v{version}" for r in ask(f"git/matching-refs/tags/v{version}")):
        raise Refused(f"there is a version {version} already")
    log = run("git", "show", f"{commit}:CHANGELOG.md")
    part = re.search(rf"^## {re.escape(version)} - \d{{4}}-\d\d-\d\d\n(.*?)(?=^## |\Z)", log,
                     re.M | re.S)  # fmt: skip
    if not part:
        raise Refused(f"the changelog has no dated part for {version}")
    number = check_ci(commit)
    print(f"{version}, commit {commit}: all {len(REQUIRED)} required jobs passed in run {number}")
    base = f"https://github.com/{REPO}/blob/v{version}/docs/"
    return version, part[1].strip().replace("](docs/", f"]({base}") + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("commit")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args(argv)
    try:
        version, notes = check(args.commit)
        if not args.publish:
            print("It may be released. To do that, add --publish")
            return 0
        tag = f"v{version}"
        run("gh", "release", "create", tag, "-R", REPO, "--target", args.commit, "--title", tag,
            "--notes-file", "-", said=notes)  # fmt: skip
        if ask(f"git/ref/tags/{tag}")["object"]["sha"] != args.commit:
            raise Refused(f"{tag} was published, but it is NOT this commit. Look at it now")
    except (Refused, OSError, ValueError, LookupError, TypeError) as error:
        print(f"Stopped: {error or type(error).__name__}", file=sys.stderr)
        return 1
    print(f"Published: https://github.com/{REPO}/releases/tag/{tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
