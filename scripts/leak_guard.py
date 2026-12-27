"""Refuse private data in the repository: sign-ins, email addresses, scans and documents.

    python scripts/leak_guard.py            # the files git tracks
    python scripts/leak_guard.py --history  # every version of every file, and the messages

It prints where a problem is and what kind, never the text itself. Extra words to look
for, one per line, can be kept outside the repository in a file named by
DRIVENORM_PRIVATE_WORDS.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
import zipfile

NAMES = re.compile(
    r"(^|/)((client|token|credentials)[^/]*\.json|\.env[^/]*|my-rules\.toml|"
    r"[^/]*\.(sqlite\w*|csv|docx?|xlsx?|pptx?|gdoc|gsheet|gslides|pdf|png|jpe?g|bundle))$",
    re.I,
)
# Made-up Office files. They are opened, and what is inside is checked like any text.
FIXTURES = re.compile(r"^tests/data/\w+\.(docx|xlsx|pptx)$")
SECRETS = {
    "Google client secret": r"GOCSPX-[\w-]{20,}",
    "Google sign-in token": r"\bya29\.[\w-]{20,}|\b1//0[\w-]{30,}",
    "Google client id": r"\b\d{9,}-[a-z0-9]{20,}\.apps\.googleusercontent\.com",
    "API key": r"\bsk-[\w-]{20,}|\bAIza[\w-]{30,}|\bAKIA[A-Z0-9]{16}\b",
    "GitHub token": r"\bgh[pousr]_\w{30,}|\bgithub_pat_\w{30,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "home folder": r"(?:/Users/|/home/|[A-Z]:\\Users\\)(?!runner\b)[A-Za-z][\w.-]+",
    "link to a Google file": r"(?:docs|drive)\.google\.com/[\w/-]*/d/[\w-]{25,}",
}
ADDRESS = re.compile(r"\b[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
# Reserved for examples, and those in commit trailers.
MADE_UP = re.compile(r"(^|\.)(example|test|example\.(com|org|net)|github\.com|anthropic\.com)$")


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout


def text_problems(text: str, words: list[str]) -> list[tuple[int, str]]:
    """Line numbers and kinds. Never the match."""
    out = []
    for n, line in enumerate(text.splitlines(), start=1):
        out += [(n, kind) for kind, p in SECRETS.items() if re.search(p, line)]
        out += [(n, "email address") for m in ADDRESS.finditer(line) if not MADE_UP.search(m[1])]
        out += [(n, "private word") for w in words if w.lower() in line.lower()]
    return out


def problems(name: str, data: bytes, words: list[str]) -> list[tuple[int, str]]:
    if FIXTURES.match(name):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            parts = [archive.read(i).decode("utf-8", "replace") for i in archive.infolist()]
        return [p for part in parts for p in text_problems(part, words)]
    if b"\0" in data[:8000]:
        return [(0, "binary file")]
    return text_problems(data.decode("utf-8", "replace"), words)


def tracked() -> list[tuple[str, bytes]]:
    names = [n for n in git("ls-files", "-z").decode().split("\0") if n and os.path.isfile(n)]
    out = []
    for name in names:
        with open(name, "rb") as source:
            out.append((name, source.read()))
    return out


def history() -> list[tuple[str, bytes]]:
    """Every file version once, plus every commit's message and author."""
    out, seen = [], set()
    for line in git("rev-list", "--all", "--objects").decode().splitlines():
        sha, _, name = line.partition(" ")
        if name and sha not in seen and git("cat-file", "-t", sha).strip() == b"blob":
            seen.add(sha)
            out.append((name, git("cat-file", "blob", sha)))
    for sha in git("rev-list", "--all").decode().split():
        shown = git("show", "-s", "--format=%an %ae%n%cn %ce%n%B", sha)
        out.append((f"commit {sha[:9]}", shown))
    return out


def every_name() -> set[str]:
    log = git("log", "--all", "-m", "--root", "--name-only", "--format=", "-z")
    return {n.strip("\n") for n in log.decode("utf-8", "replace").split("\0") if n.strip("\n")}


def main() -> int:
    p = argparse.ArgumentParser(description="Refuse private data in the repository.")
    p.add_argument("--history", action="store_true", help="also check every earlier version")
    args = p.parse_args()
    words: list[str] = []
    if path := os.environ.get("DRIVENORM_PRIVATE_WORDS"):
        with open(path, encoding="utf-8") as source:
            words = [w.strip() for w in source if w.strip()]
    found = 0
    items = tracked() + (history() if args.history else [])
    names = {n for n, _ in tracked()} | (every_name() if args.history else set())
    for n, name in enumerate(sorted(names), start=1):
        if NAMES.search(name) and not FIXTURES.match(name):
            found += 1
            print(f"{name}: a kind of file that must stay private")
        for _, kind in text_problems(name, words):  # so the name itself is not shown
            found += 1
            print(f"file name {n} of {len(names)} in A-Z order: {kind}")
    for name, data in items:
        for line, kind in problems(name, data, words):
            found += 1
            print(f"{name}, line {line}: {kind}")
    print(f"Checked {len(items)} files and versions: {found or 'no'} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
