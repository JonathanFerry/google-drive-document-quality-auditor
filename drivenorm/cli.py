"""Command line: login, learn, baseline, rules, features, check, demo; and for changing files
review, preview, apply, rejections, history.

Exit codes: 0 done; 1 done, but something could not be read or understood; 2 something
for you to put right; 3 an unexpected answer from Google; 130 stopped with Ctrl-C.
"""

from __future__ import annotations

import argparse
import io
import os
import sqlite3
import sys
import warnings
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from googleapiclient.errors import HttpError

import drivenorm
from drivenorm import report
from drivenorm.audit import run_audit
from drivenorm.baseline import Baseline
from drivenorm.drive import (
    SCOPES,
    WRITE_SCOPES,
    Drive,
    DriveError,
    file_id,
    login,
    token_account,
)
from drivenorm.features import CHECKS
from drivenorm.files import InRepository, outside_repositories, write_private
from drivenorm.normalize import commands as normalize
from drivenorm.normalize.ledger import Ledger
from drivenorm.publish import publish
from drivenorm.readers.local import Unreadable, new_facts, read_path
from drivenorm.rules import RulesError, load_rules, parse_rules, to_toml
from drivenorm.scan import refresh_scope, scan
from drivenorm.store import (
    UNREADABLE,
    BaselineInfo,
    FileStatus,
    Store,
    StoreError,
    status_of,
)
from drivenorm.wishes import understand


def home() -> Path:
    """Sign-in, rules and baseline. Outside the code folder, so they cannot be committed."""
    return Path(os.environ.get("DRIVENORM_HOME") or Path.home() / ".config" / "drivenorm")


def token_file() -> Path:
    return home() / "token.json"


def write_token_file() -> Path:
    """The sign-in that may change files. Only ``apply`` ever opens it."""
    return home() / "write-token.json"


def rules_file() -> Path:
    return home() / "rules.toml"


def rows(text: str) -> int:
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError("must be a whole number, 1 or more")
    return int(text)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="drivenorm", description=drivenorm.__doc__)
    p.add_argument("--version", action="version", version=drivenorm.__version__)
    commands = p.add_subparsers(dest="command", required=True)

    c = commands.add_parser("login", help="sign in to Google (once)")
    c.add_argument("client_file", type=Path, help="the OAuth client file from Google Cloud")
    c.add_argument("--write", action="store_true",
                   help="also allow drivenorm apply to change files that you approved")  # fmt: skip

    commands.add_parser("logout-write", help="take back the permission to change files")

    learn = commands.add_parser("learn", help="record how your Drive looks now, as the baseline")
    learn.add_argument("--refresh", action="store_true", help="replace the recorded baseline")
    learn.add_argument("--allow-incomplete", action="store_true",
                       help="record it even when some files could not be read")  # fmt: skip

    commands.add_parser("baseline", help="show the recorded baseline")

    c = commands.add_parser("rules", help="turn a list of your own rules into a rules file")
    c.add_argument("list_file", type=Path, help="a text file, one rule per line, or a .toml file")
    c.add_argument("--save", action="store_true", help="use these rules from now on")
    c.add_argument("--accept-partial", action="store_true",
                   help="save even though some lines were not understood")  # fmt: skip

    commands.add_parser("features", help="list everything that is checked")

    check = commands.add_parser("check", help="report how files differ")
    check.add_argument("target", nargs="*", help="a Drive link, or a .docx, .xlsx or .pptx file")
    check.add_argument("--all", action="store_true", help="check your whole Drive")
    check.add_argument("--folder", metavar="PATH", help="check one folder, e.g. Reports/2025")
    check.add_argument("--csv", type=_path, metavar="FILE", help="save the findings as CSV")
    check.add_argument("--json", type=_path, metavar="FILE", help="save the full record as JSON")
    check.add_argument("--sheet", action="store_true", help="save it as a new Google Sheet")
    check.add_argument("--hints", action="store_true",
                       help="also list weaker signs, apart from the findings; only here and in "
                            "--json, and never proposed as a change")  # fmt: skip

    review = commands.add_parser("review", help="propose changes in a temporary Google Sheet")
    review.add_argument("target", nargs="*", help="a Drive link to a file of your own")
    review.add_argument("--all", action="store_true", help="propose changes for your whole Drive")
    review.add_argument("--folder", metavar="PATH", help="only for one folder")
    review.add_argument("--rules-only", action="store_true",
                        help="only what your own rules ask, not what is just unusual")  # fmt: skip
    one = review.add_mutually_exclusive_group()
    one.add_argument("--renew", action="store_true",
                     help="propose anew what is out of date, failed or in conflict")  # fmt: skip
    one.add_argument("--give-up", action="store_true", help="drop the open review and its Sheet")

    preview = commands.add_parser("preview", help="show what apply would do; changes nothing")
    apply = commands.add_parser("apply", help="make the changes that you approved")
    apply.add_argument("--confirm", metavar="CODE", help="the code that preview gave")

    c = commands.add_parser("rejections", help="what you rejected and is not proposed again")
    c.add_argument("--allow", nargs="+", default=[], metavar="ID", help="propose these again")
    c.add_argument("--allow-all", action="store_true", help="forget all rejections")
    commands.add_parser("history", help="what was changed, and how to take it back")

    commands.add_parser("demo", help="see a report on made-up files; needs no Google account")
    for c in (learn, check, review, preview, apply):
        c.add_argument("--max-rows", type=rows, default=5000, metavar="N",
                       help="rows to read from each spreadsheet tab (default: 5000)")  # fmt: skip
    return p


class Session:
    """What one command needs, opened only when it is needed."""

    def __init__(self, max_rows: int = 5000) -> None:
        self.max_rows = max_rows
        self._drive: Drive | None = None
        self._store: Store | None = None
        self._writer: Drive | None = None
        self._ledger: Ledger | None = None

    @property
    def drive(self) -> Drive:
        self._drive = self._drive or Drive.connect(token_file(), self.max_rows)
        return self._drive

    @property
    def store(self) -> Store:
        """Each Google account has a store of its own."""
        if self._store is None:
            account = token_account(token_file()) or self.drive.account
            self._store = Store(home() / "accounts" / account / "drive.sqlite", account)
        return self._store

    @property
    def writer(self) -> Drive:
        """The other sign-in, which may change files. It has to be of the same account."""
        if self._writer is None:
            writer = Drive.connect(write_token_file(), self.max_rows, WRITE_SCOPES)
            if writer.account != self.drive.account:
                raise DriveError(
                    "The permission to change files belongs to another Google account. Sign in "
                    "with the same one: drivenorm login CLIENT_FILE --write"
                )
            self._writer = writer
        return self._writer

    @property
    def ledger(self) -> Ledger:
        if self._ledger is None:
            self._ledger = Ledger(self.store.path.with_name("changes.sqlite"), self.store.account)
        return self._ledger

    @property
    def signed_in(self) -> bool:
        return token_file().exists()

    def baseline_info(self) -> BaselineInfo | None:
        info = self.store.baseline_info() if self.signed_in else None
        if info and not info.current:
            raise DriveError(
                "Your baseline was recorded by another version of drivenorm, which read files "
                "differently. Run: drivenorm learn --refresh"
            )
        return info

    def learned(self) -> tuple[Baseline, BaselineInfo | None]:
        """The baseline as it is now, and what a report says about it. Ask after the scan: a
        scan takes out files that left your My Drive."""
        rules = load_rules(rules_file())
        if not self.signed_in:
            return Baseline(rules), None
        info, files = self.store.learned()
        return Baseline(rules, files, self.store.places()), info

    def baseline(self) -> Baseline:
        return self.learned()[0]

    def close(self) -> None:
        if self._store:
            self._store.close()
        if self._ledger:
            self._ledger.close()


NONE_RECORDED = "no baseline was recorded"


def run_learn(session: Session, refresh: bool, allow_incomplete: bool) -> int:
    old = session.store.baseline_info()
    if old and not refresh and not old.current:
        session.baseline_info()  # says that it is out of date, and what to do
    if old and not refresh:
        print(f"Your baseline was recorded on {old.recorded[:10]}. To replace it: "
              "drivenorm learn --refresh")  # fmt: skip
        return 0
    load_rules(rules_file())  # a mistake in the rules is better found before a long scan
    missed = scan(session.drive, session.store, "yes" if allow_incomplete else "if complete")
    if missed and not allow_incomplete:
        said = f"your old baseline of {old.recorded[:10]} was kept" if old else NONE_RECORDED
        print(f"\n{missed:,} files could not be read, so {said}. Run this again, or accept the "
              "gaps with --allow-incomplete")  # fmt: skip
        return 1
    print("\n" + report.describe_baseline(*session.learned()))
    return 1 if missed else 0


def run_rules(list_file: Path, save: bool, accept_partial: bool) -> int:
    if not list_file.is_file():
        raise RulesError(f"No such file: {list_file}")
    text = list_file.read_text("utf-8-sig")
    unknown: list[str] = []
    active = load_rules(rules_file()) if save and list_file.suffix.lower() != ".toml" else None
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
        if active and (active.exemptions or active != type(active)(active.rules, active.places)):
            result.rules.exemptions = active.exemptions
            result.rules.settings = active.settings
            print("Kept from your current rules: its settings and exemptions")
        toml = to_toml(result.rules)
        parse_rules(toml)
    if not save:
        print("\nNothing saved yet. To use these rules, run it again with --save")
        return 1 if unknown else 0
    if unknown and not accept_partial:
        print("\nNothing saved, because some lines were not understood. Change them, or save "
              "the rest with --save --accept-partial")  # fmt: skip
        return 1
    target = rules_file()
    if target.exists():
        backup = target.with_name(f"rules {datetime.now():%Y-%m-%d %H%M%S %f}.toml")
        write_private(backup, target.read_text("utf-8"))
        print(f"\nYour earlier rules are kept in {backup}")
    write_private(target, toml)
    print(f"\nSaved to {target}, where you can change them")
    return 1 if unknown else 0


def read_target(path: Path, max_rows: int) -> FileStatus:
    """A file on this computer. One that cannot be read is part of the report."""
    try:
        return status_of(read_path(path, max_rows))
    except Unreadable as error:
        facts = new_facts(path)  # refuses a file of another type, which is a typing mistake
        return replace(status_of(facts), status=UNREADABLE, detail=str(error), facts=None)


def read_link(session: Session, target: str) -> FileStatus:
    meta = session.drive.get_file(target)
    try:
        return status_of(session.drive.read(meta))
    except Unreadable as error:
        fmt, _ = session.drive.key(meta)
        return FileStatus(
            meta["id"], meta["name"], meta["path"], fmt, UNREADABLE, str(error),
            meta.get("modifiedTime", ""), url=meta.get("webViewLink", ""),
            folder_ids=tuple(meta["folder_ids"]),
        )  # fmt: skip


def run_check(session: Session, args: argparse.Namespace) -> int:
    if not (args.target or args.all or args.folder):
        raise DriveError("Say what to check: a link, a file, --folder PATH or --all")
    # Mistakes in what was typed or in the rules come before any sign-in message.
    local = [p for t in args.target if (p := Path(t).expanduser()).is_file()]
    remote = [t for t in args.target if not Path(t).expanduser().is_file()]
    for target in remote:
        file_id(target)
    for path in (args.csv, args.json):
        if path and path.exists():
            raise DriveError(f"{path} already exists and is not replaced. Choose another name")
        if path:
            outside_repositories(path)
    one, other = (str(p.resolve()).casefold() if p else "" for p in (args.csv, args.json))
    if one and one == other:
        raise DriveError("--csv and --json need two different files")
    load_rules(rules_file())
    files = [read_target(p, args.max_rows) for p in local]

    needs_scan = args.all or args.folder
    missed = 0
    if needs_scan or remote or session.signed_in:
        first_time = not (session.signed_in and session.baseline_info())
        if needs_scan or first_time:
            if first_time:
                print("First run: recording how your Drive looks now, as the baseline")
            missed = scan(session.drive, session.store, "if complete" if first_time else "no")
            print()
            if first_time and missed:
                print(f"{missed:,} files could not be read, so {NONE_RECORDED}")
        else:
            refresh_scope(session.drive, session.store)
    baseline, info = session.learned()
    if not len(baseline):
        said = "only your rules apply" if baseline.rules.rules else "nothing can be compared"
        todo = "drivenorm learn" if session.signed_in else "drivenorm login, then drivenorm learn"
        if missed:
            todo += " --allow-incomplete, if those files can be left out"
        print(f"No baseline yet, so {said}. Run: {todo}\n")

    scope = "single files"
    if needs_scan:
        folder = "" if args.all else args.folder.strip("/") + "/"
        scope = "whole Drive" if args.all else f"folder {folder.rstrip('/')}"
        scanned = [f for f in session.store.files() if f.path.startswith(folder)]
        if not scanned:
            raise DriveError(f"No files that can be checked in {args.folder or 'your Drive'}")
        files += scanned
    files += [read_link(session, t) for t in remote]
    files = list({f.file_id: f for f in files}.values())

    audit = run_audit(
        scope, files, baseline, info, max_rows=args.max_rows, duplicates=needs_scan,
        whole=args.all, hints=args.hints,
        unsupported=session.store.unsupported if args.all else None,
    )  # fmt: skip
    if args.csv:
        report.to_csv(audit, args.csv)
        print(f"Saved {args.csv}")
    if args.json:
        report.to_json(audit, args.json)
        print(f"Saved {args.json}")
    if args.sheet:
        norm = baseline.norm("sheet", "font")
        title = f"Drive check {datetime.now():%Y-%m-%d %H.%M}"
        font = norm.value if norm else "Arial"
        with session.store.publishing():
            link, new = publish(session.drive, audit, title, font, session.store.add_report)
        print("Saved" if new else "The same report was already saved:", link)
    if not (args.csv or args.json or args.sheet):
        print(report.to_text(audit.findings) + "\n")
    if args.hints and not args.json:
        print(report.hints_text(audit) + "\n")
    print(report.summary(audit))
    return 0 if audit.complete and (info or not missed) else 1


def _path(text: str) -> Path:
    return Path(text).expanduser()  # a shell leaves the ~ of --csv=~/a.csv


def run(args: argparse.Namespace) -> int:
    if args.command not in ("demo", "features"):
        outside_repositories(home())  # before any sign-in or reading
    if args.command == "login":
        if not args.client_file.is_file():
            raise DriveError(f"No such file: {args.client_file}")
        if args.write:
            login(args.client_file, write_token_file(), WRITE_SCOPES)
            print("drivenorm apply can now make the changes that you approve. To take this back: "
                  "drivenorm logout-write")  # fmt: skip
            return 0
        login(args.client_file, token_file(), SCOPES)
        print("Signed in. Next: drivenorm learn")
        return 0
    if args.command == "logout-write":
        write_token_file().unlink(missing_ok=True)
        print("The permission to change files was removed from this computer. To withdraw it at "
              "Google as well: myaccount.google.com/connections")  # fmt: skip
        return 0
    if args.command == "rules":
        return run_rules(args.list_file, args.save, args.accept_partial)
    if args.command == "features":
        width = max(map(len, CHECKS))
        for name, meaning in CHECKS.items():
            print(f"{name:<{width}}  {meaning}")
        return 0
    if args.command == "demo":
        from drivenorm.demo import run_demo

        run_demo()
        return 0
    session = Session(getattr(args, "max_rows", 5000))
    try:
        if args.command == "learn":
            return run_learn(session, args.refresh, args.allow_incomplete)
        if args.command == "baseline":
            if not session.store.baseline_info():
                raise DriveError("No baseline yet. Run: drivenorm learn")
            refresh_scope(session.drive, session.store)
            print(report.describe_baseline(*session.learned()))
            return 0
        if args.command == "check":
            return run_check(session, args)
        if args.command == "review":
            if args.renew or args.give_up:
                return normalize.renew(session) if args.renew else normalize.give_up(session)
            return normalize.run_review(session, args.target, args.folder, args.all,
                                        args.rules_only)  # fmt: skip
        if args.command == "preview":
            return normalize.run_preview(session)
        if args.command == "apply":
            return normalize.run_apply(session, args.confirm)
        if args.command == "rejections":
            return normalize.run_rejections(session, args.allow, args.allow_all)
        return normalize.run_history(session)
    finally:
        session.close()


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a Windows console may not know ● or →
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    # It warns about parts of a file that it skips, none of which are checked here.
    warnings.filterwarnings("ignore", module="openpyxl")
    args = parser().parse_args(argv)
    try:
        return run(args)
    except (DriveError, RulesError, StoreError, Unreadable, InRepository) as error:
        print(f"drivenorm: {report.printable(str(error))}", file=sys.stderr)
        return 2
    except sqlite3.Error as error:  # a full disk, or another run that holds on to the store
        print(f"drivenorm: The saved scan could not be used: {error}", file=sys.stderr)
        return 2
    except UnicodeDecodeError:
        print("drivenorm: That file is not a text file in UTF-8", file=sys.stderr)
        return 2
    except OSError as error:  # a full disk, a folder that cannot be written to
        path = error.filename2 or error.filename
        reason = f"{path}: {error.strerror}" if path else error
        print(f"drivenorm: {reason}", file=sys.stderr)
        return 2
    except HttpError as error:
        print(f"drivenorm: Google answered {error.resp.status}: {error.reason}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\nStopped. What was read is saved; the next run goes on from here", file=sys.stderr)
        return 130
