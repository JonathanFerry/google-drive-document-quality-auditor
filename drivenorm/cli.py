"""Command line: login, learn, baseline, rules, features, check, demo."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from googleapiclient.errors import HttpError

import drivenorm
from drivenorm import report
from drivenorm.baseline import Baseline
from drivenorm.compare import compare, duplicate_names
from drivenorm.drive import GOOGLE_SHEET, Drive, DriveError, file_id, login
from drivenorm.facts import FileFacts
from drivenorm.features import FEATURES
from drivenorm.readers.local import Unreadable, read_path
from drivenorm.rules import RulesError, load_rules, parse_rules, to_toml
from drivenorm.store import Store
from drivenorm.wishes import understand


def home() -> Path:
    """Sign-in, rules and baseline. Outside the code folder, so they cannot be committed."""
    return Path(os.environ.get("DRIVENORM_HOME") or Path.home() / ".config" / "drivenorm")


def token_file() -> Path:
    return home() / "token.json"


def rules_file() -> Path:
    return home() / "rules.toml"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="drivenorm", description=drivenorm.__doc__)
    p.add_argument("--version", action="version", version=drivenorm.__version__)
    commands = p.add_subparsers(dest="command", required=True)

    c = commands.add_parser("login", help="sign in to Google (once)")
    c.add_argument("client_file", type=Path, help="the OAuth client file from Google Cloud")

    learn = commands.add_parser("learn", help="record how your Drive looks now, as the baseline")
    learn.add_argument("--refresh", action="store_true", help="replace the recorded baseline")

    commands.add_parser("baseline", help="show the recorded baseline")

    c = commands.add_parser("rules", help="turn a list of your own rules into a rules file")
    c.add_argument("list_file", type=Path, help="a text file, one rule per line, or a .toml file")
    c.add_argument("--save", action="store_true", help="use these rules from now on")

    commands.add_parser("features", help="list everything that is checked")

    check = commands.add_parser("check", help="report how files differ")
    check.add_argument("target", nargs="*", help="a Drive link, or a .docx, .xlsx or .pptx file")
    check.add_argument("--all", action="store_true", help="check your whole Drive")
    check.add_argument("--folder", metavar="PATH", help="check one folder, e.g. Reports/2025")
    check.add_argument("--csv", type=Path, metavar="FILE", help="save the report as a CSV file")
    check.add_argument("--sheet", action="store_true", help="save it as a new Google Sheet")

    commands.add_parser("demo", help="see a report on made-up files; needs no Google account")
    for c in (learn, check):
        c.add_argument("--max-rows", type=int, default=5000, metavar="N",
                       help="rows to read from each spreadsheet tab (default: 5000)")  # fmt: skip
    return p


# Files read at the same time. Spreadsheets are limited by Google, so they get
# readers of their own and do not hold up the rest.
READERS, SHEET_READERS = 6, 3


def scan(drive: Drive, store: Store) -> int:
    """Read new and changed files. Returns how many could not be read."""
    files = drive.list_files()
    store.keep_only(f["id"] for f in files)
    todo = [f for f in files if not store.is_current(f["id"], f.get("modifiedTime", ""), f["path"])]
    print(f"{len(files):,} files in your Drive, {len(todo):,} new or changed")
    failed = 0
    others, sheets = ThreadPoolExecutor(READERS), ThreadPoolExecutor(SHEET_READERS)
    try:
        for number, reading in enumerate(
            as_completed(
                [
                    (sheets if f["mimeType"] == GOOGLE_SHEET else others).submit(drive.read, f)
                    for f in todo
                ]
            ),
            1,
        ):
            try:
                store.save(reading.result())
            except Unreadable as error:
                failed += 1
                print(f"  skipped: {error}", file=sys.stderr)
            if number % 25 == 0 or number == len(todo):
                print(f"  read {number:,} of {len(todo):,}", flush=True)
    finally:  # after an error, do not start on the files still waiting
        for pool in (others, sheets):
            pool.shutdown(cancel_futures=True)
    if failed:
        print(f"{failed:,} could not be read, so they are not in the report")
    return failed


class Session:
    """What one command needs, opened only when it is needed."""

    def __init__(self, max_rows: int = 5000) -> None:
        self.max_rows = max_rows
        self.store = Store(home() / "drive.sqlite")
        self._drive: Drive | None = None

    @property
    def drive(self) -> Drive:
        self._drive = self._drive or Drive.connect(token_file(), self.max_rows)
        return self._drive

    def baseline(self) -> Baseline:
        return Baseline(load_rules(rules_file()), self.store.baseline())


def run_learn(session: Session, refresh: bool) -> int:
    recorded = session.store.recorded()
    if recorded and not refresh:
        print(f"Your baseline was recorded on {recorded}. To replace it: drivenorm learn --refresh")
        return 0
    failed = scan(session.drive, session.store)
    session.store.record_baseline()
    print("\n" + report.describe_baseline(session.baseline(), session.store.recorded()))
    return 1 if failed else 0


def run_rules(list_file: Path, save: bool) -> int:
    if not list_file.is_file():
        raise RulesError(f"No such file: {list_file}")
    text = list_file.read_text("utf-8")
    unknown: list[str] = []
    if list_file.suffix.lower() == ".toml":
        parse_rules(text)
        toml = text
        print("The rules file is valid")
    else:
        result = understand(text)
        for heading, pairs in (("Became rules", result.lines),
                               ("Needs no rule", result.covered)):  # fmt: skip
            if pairs:
                print(f"{heading}:")
                for line, meaning in pairs:
                    print(f"  {line}\n    -> {meaning}")
        unknown = result.unknown
        if unknown:
            print("Not understood, so not used (see drivenorm features):")
            for line in unknown:
                print(f"  {line}")
        toml = to_toml(result.rules)
        parse_rules(toml)
    if not save:
        print("\nNothing saved yet. To use these rules, run it again with --save")
        return 1 if unknown else 0
    target = rules_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        backup = target.with_name(f"rules {datetime.now():%Y-%m-%d %H%M%S}.toml")
        target.rename(backup)
        print(f"\nYour earlier rules are kept in {backup}")
    target.write_text(toml, "utf-8")
    print(f"\nSaved to {target}, where you can change them")
    return 1 if unknown else 0


def run_check(session: Session, args: argparse.Namespace) -> int:
    if not (args.target or args.all or args.folder):
        raise DriveError("Say what to check: a link, a file, --folder PATH or --all")
    store = session.store
    # Mistakes in what was typed come before any sign-in message.
    local = [p for t in args.target if (p := Path(t).expanduser()).is_file()]
    remote = [t for t in args.target if not Path(t).expanduser().is_file()]
    for target in remote:
        file_id(target)
    targets: list[FileFacts] = [read_path(p, args.max_rows) for p in local]

    needs_scan = args.all or args.folder
    first_time = not store.recorded()
    failed = 0
    if needs_scan or (first_time and (remote or token_file().exists())):
        if first_time:
            print("First run: recording how your Drive looks now, as the baseline")
        failed = scan(session.drive, store)
        if first_time:
            store.record_baseline()
        print()
    baseline = session.baseline()
    if not len(baseline):
        said = (
            "only your rules apply" if baseline.rules.rules else "there is nothing to compare with"
        )
        print(f"No baseline yet, so {said}. Run: drivenorm login, then drivenorm learn\n")

    if needs_scan:
        prefix = "" if args.all else args.folder.strip("/") + "/"
        scanned = [f for f in store.files() if f.path.startswith(prefix)]
        if not scanned:
            raise DriveError(f"No files that can be checked in {args.folder or 'your Drive'}")
        targets += scanned
    targets += [session.drive.read(session.drive.get_file(t)) for t in remote]

    findings = [
        finding for facts in targets for finding in compare(facts, baseline, thin=len(targets) == 1)
    ]
    if needs_scan:
        findings += duplicate_names(targets)
    if args.csv:
        report.to_csv(findings, args.csv)
        print(f"Saved {args.csv}")
    if args.sheet:
        norm = baseline.norm("sheet", "font")
        title = f"Drive check {datetime.now():%Y-%m-%d %H.%M}"
        font = norm[0] if norm else "Arial"
        print("Saved", report.to_google_sheet(session.drive.sheets, findings, title, font))
    if not (args.csv or args.sheet):
        print(report.to_text(findings) + "\n")
    print(report.summary(findings, len(targets)))
    return 1 if failed else 0


def run(args: argparse.Namespace) -> int:
    if args.command == "login":
        if not args.client_file.is_file():
            raise DriveError(f"No such file: {args.client_file}")
        login(args.client_file, token_file())
        print("Signed in. Next: drivenorm learn")
        return 0
    if args.command == "rules":
        return run_rules(args.list_file, args.save)
    if args.command == "features":
        width = max(map(len, FEATURES))
        for name, meaning in FEATURES.items():
            print(f"{name:<{width}}  {meaning}")
        return 0
    if args.command == "demo":
        from drivenorm.demo import run_demo

        run_demo()
        return 0
    session = Session(getattr(args, "max_rows", 5000))
    try:
        if args.command == "learn":
            return run_learn(session, args.refresh)
        if args.command == "baseline":
            recorded = session.store.recorded()
            if not recorded:
                raise DriveError("No baseline yet. Run: drivenorm learn")
            print(report.describe_baseline(session.baseline(), recorded))
            return 0
        return run_check(session, args)
    finally:
        session.store.close()


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return run(args)
    except (DriveError, RulesError, Unreadable) as error:
        print(f"drivenorm: {error}", file=sys.stderr)
        return 2
    except HttpError as error:
        print(f"drivenorm: Google answered {error.resp.status}: {error.reason}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\nStopped. What was read is saved; the next run goes on from here", file=sys.stderr)
        return 130
