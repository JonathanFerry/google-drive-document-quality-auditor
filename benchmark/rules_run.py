"""Are a person's rules carried out? For every kind of rule, in every format.

    python -m benchmark.rules_run                         the development set
    python -m benchmark.rules_run --set rules-holdout     the held-out set
    python -m benchmark.rules_run --save | --check        as in benchmark.run

The unit is one value of one check in one file: an em dash in a document whose folder only
allows hyphens. The tool has to report that value for that file, by the right rule and with
the right level, and has to say what the rules leave instead.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmark.rules_corpus import FAMILIES, SETS, RuledFile, build
from benchmark.run import RESULTS, fingerprint, rates, run_tool
from drivenorm.colors import GOOGLE_PALETTE

LOCK = Path(__file__).parent / "rules-holdout.lock.json"


@dataclass(frozen=True)
class Unit:
    family: str
    format: str
    scenario: str
    deviation: bool
    flagged: bool
    level: bool = True  # said "to fix" or "to review" as the rule has it
    remedy: str = ""  # what kind of answer the key has
    remedied: bool = False  # the tool has the same


def _remedy(wanted: list[str] | None) -> str:
    if wanted is None:
        return "not said, so left to the person"
    if wanted == ["google palette"]:
        return "any color of the picker, so the tool names one"
    kinds = ("remove it", "one value")
    return kinds[len(wanted)] if len(wanted) < 2 else "several values, so left to the person"


def score(files: Iterable[RuledFile], report: dict[str, Any], scenario: str
          ) -> tuple[list[Unit], Counter[str]]:  # fmt: skip
    said = {
        (f["file_id"], f["feature"], f["value"] if f["feature"] != "location" else f["folder"]): f
        for f in report["findings"] if f["basis"] == "your rule"
    }  # fmt: skip
    statuses = {f["file_id"]: f["status"] for f in report["files"]}
    checks = {f["file_id"]: f["checks"] for f in report["coverage"]["files"]}
    units, rest = [], Counter[str]()
    for f in files:
        if f.unread:
            rest["values in unread files"] += sum(map(len, f.wrong.values()))
            rest["unread files"] += 1
            rest["unread files disclosed"] += statuses[f.id] == (
                "exempt" if f.exempt else "unreadable"
            )
            continue
        for family, values in f.has.items():
            bad = {w.value: w for w in f.wrong.get(family, []) if w.seen}
            for value in values:
                found = said.pop((f.id, family, value), None)
                w = bad.get(value)
                if value in f.on_purpose.get(family, []):
                    rest["exempt values"] += 1
                    rest["exempt values left alone"] += not found
                    rest["exempt values shown as exempt"] += checks[f.id][family] == "exempt"
                units.append(
                    Unit(family, f.format, scenario, w is not None, found is not None,
                         level=not (w and found) or found["level"] == w.level,
                         remedy=_remedy(w.wanted) if w else "",
                         remedied=bool(w and found) and _same(found["wanted"], w.wanted))
                )  # fmt: skip
        for family, wrong in f.wrong.items():
            for w in wrong:
                if not w.seen:
                    rest["values beyond the row limit"] += 1
                    # A value that is also in the rows that were read is reported for those.
                    rest["values beyond the row limit disclosed"] += (
                        statuses[f.id] == "partial" and checks[f.id][family] != "complies"
                    )
    rest["reported, but in no file"] += len(said)
    return units, rest


def _same(said: list[str] | None, wanted: list[str] | None) -> bool:
    if wanted == ["google palette"]:  # which one looks nearest is not judged here
        return said is not None and len(said) == 1 and said[0] in GOOGLE_PALETTE
    return said == wanted if said is None or wanted is None else sorted(said) == sorted(wanted)


def measure(which: str) -> dict[str, Any]:
    drives = build(which)
    units: list[Unit] = []
    rest: Counter[str] = Counter()
    for d in drives:
        scenario = d.spec.name.rpartition(",")[0]
        found, more = score(d.files, run_tool(d, row_heights=True), scenario)  # type: ignore[arg-type]
        units += found
        rest += more

    def by(key: Callable[[Unit], str]) -> dict[str, Any]:
        groups: dict[str, list[Unit]] = defaultdict(list)
        for u in units:
            groups[key(u)].append(u)
        return {k: _rates(v) for k, v in sorted(groups.items())}

    remedies = defaultdict(lambda: [0, 0])
    for u in units:
        if u.deviation and u.flagged:
            remedies[u.remedy][0] += u.remedied
            remedies[u.remedy][1] += 1
    return {
        "set": which,
        "corpus": fingerprint(drives),
        "drives": len(drives),
        "files": sum(len(d.files) for d in drives),
        "kinds of rule": len(FAMILIES),
        "all": _rates(units),
        "level right": [sum(u.level for u in units if u.deviation and u.flagged),
                        sum(u.deviation and u.flagged for u in units)],
        "what the rules leave, said correctly": dict(sorted(remedies.items())),
        "rest": dict(sorted(rest.items())),
        "by check": by(lambda u: u.family),
        "by format": by(lambda u: u.format),
        "by scenario": by(lambda u: u.scenario),
    }  # fmt: skip


def _rates(units: list[Unit]) -> dict[str, Any]:
    return rates(units)  # type: ignore[arg-type]


def show(result: dict[str, Any]) -> str:
    def shown(share: float | None) -> str:
        return "    -" if share is None else f"{share:6.1%}"

    lines = [f"{result['set']}: {result['drives']} Drives, {result['files']} files, "
             f"{result['kinds of rule']} kinds of rule"]  # fmt: skip
    for title in ("all", "by format", "by scenario", "by check"):
        groups = {"all": result["all"]} if title == "all" else result[title]
        lines += ["", f"{title:<30}  units    tp   fp   fn  precision  recall"]
        lines += [
            f"  {name:<28}  {r['units']:5} {r['tp']:5} {r['fp']:4} {r['fn']:4}"
            f"     {shown(r['precision'])}  {shown(r['recall'])}"
            for name, r in groups.items()
        ]
    lines += ["", f"level right: {result['level right'][0]} of {result['level right'][1]}"]
    for name, (n, total) in result["what the rules leave, said correctly"].items():
        lines.append(f"{name}: {n} of {total} said correctly")
    lines += [f"{name}: {n}" for name, n in result["rest"].items()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Measure whether rules are carried out.")
    p.add_argument("--set", choices=list(SETS), default="rules-development")
    p.add_argument("--save", action="store_true", help="write the results")
    p.add_argument("--check", action="store_true", help="fail if a saved number changed")
    args = p.parse_args(argv)
    if args.set == "rules-holdout":
        locked = json.loads(LOCK.read_text("utf-8"))["corpus"]
        if fingerprint(build(args.set)) != locked:
            print("The held-out set changed after it was locked", file=sys.stderr)
            return 1
    result = measure(args.set)
    print(show(result))
    path = RESULTS / f"{args.set}.json"
    if args.save:
        path.write_text(json.dumps(result, indent=1) + "\n", "utf-8")
    if args.check:
        if json.loads(json.dumps(result)) != json.loads(path.read_text("utf-8")):
            print(f"The results differ from {path.name}", file=sys.stderr)
            return 1
        print(f"The same as {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
