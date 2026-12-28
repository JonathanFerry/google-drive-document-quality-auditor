"""How much is found in Drives that are not tidy? See mixed_corpus.py and docs/validation.md.

    python -m benchmark.mixed_run                       the development set
    python -m benchmark.mixed_run --set mixed-holdout   the held-out set
    python -m benchmark.mixed_run --save | --check      as in benchmark.run
    python -m benchmark.mixed_run --compare OLD NEW     two results of the same set

Explicit rules, learned conventions and both together are counted apart. Everything that is
flagged counts, also a check that has nothing to do with what was planted.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import drivenorm.report
from benchmark import mixed_corpus
from benchmark.corpus import MAX_ROWS, Drive
from benchmark.run import (
    NAME_GAPS_NOT_COUNTED,
    NOT_SCORED,
    PROPERTY,
    RESULTS,
    Unit,
    _count,
    _size,
    fingerprint,
    interval,
    rates,
    run_tool,
)

LOCK = Path(__file__).parent / "mixed-holdout.lock.json"
DEVELOPMENT = ("1", 60)  # seed, Drives
RULE, LEARNED = "your rule", "baseline"
HINTS = ["--hints"] if hasattr(drivenorm.report, "hints_text") else []  # not before 0.6.0


def drives(which: str) -> list[Drive]:
    if which == "mixed-development":
        return mixed_corpus.build(which, *DEVELOPMENT)
    lock = json.loads(LOCK.read_text("utf-8"))
    made = mixed_corpus.build(which, lock["seed"], lock["drives"])
    if fingerprint(made) != lock["corpus"]:
        raise SystemExit("The held-out set changed after it was locked")
    return made


def score(d: Drive, report: dict[str, Any]) -> tuple[list[Unit], Counter[str]]:
    said: dict[tuple[str, str], str] = {}
    for f in report["findings"]:
        if f["level"] != "info" and f["feature"] not in NOT_SCORED:
            key = (f["file_id"], PROPERTY.get(f["feature"], f["feature"]))
            if said.get(key) != RULE:
                said[key] = f["basis"]
    gaps = {
        (f["file_id"], PROPERTY.get(check, ""))
        for f in report["files"] for text in f["not_judged"]
        if (check := text.split(":")[0].split(",")[0]) not in NAME_GAPS_NOT_COUNTED
    }  # fmt: skip
    weak = {
        (f["file_id"], PROPERTY.get(f["feature"], f["feature"])) for f in report.get("hints", [])
    }
    units, rest = [], Counter[str]()
    for f in d.files:
        if f.unread:
            rest["unread files"] += 1
            continue
        extra = {name for fid, name in said if fid == f.id} - f.shows
        rest["flags on what was not planted"] += len(extra)
        too_long = f.kind == "sheet" and len(f.paragraphs) > MAX_ROWS
        for name in sorted(f.shows | extra):
            key = (f.id, name)
            wrong = name in f.planted and name in f.shows
            rest["hints that are right" if wrong else "hints that are wrong"] += (
                key in weak and key not in said
            )
            units.append(Unit(
                d.spec.name, d.spec.files, f.format, name, wrong, key in said,
                RULE if name in f.ruled else LEARNED, said.get(key, ""),
                f.planted.get(name) or f.exceptions.get(name, ""),
                key in gaps or (too_long and name not in ("name", "location")),
            ))  # fmt: skip
    return units, rest


def table(units: list[Unit]) -> dict[str, Any]:
    out = rates(units)
    for what in ("precision", "recall"):
        out[f"{what} interval"] = interval(units, what)
    out["not judged"] = sum(u.disclosed and not u.flagged for u in units)
    out["missed and not judged"] = sum(u.disclosed and u.deviation and not u.flagged for u in units)
    return out


def measure(which: str) -> tuple[dict[str, Any], list[Unit]]:
    made = drives(which)
    units: list[Unit] = []
    rest: Counter[str] = Counter()
    for d in made:
        found, more = score(d, run_tool(d, row_heights=True, more=HINTS))
        units += found
        rest += more
    learned = [u for u in units if u.basis == LEARNED]

    def by(key: Callable[[Unit], str]) -> dict[str, Any]:
        groups: dict[str, list[Unit]] = defaultdict(list)
        for u in learned:
            groups[key(u)].append(u)
        return {k: rates(v) for k, v in sorted(groups.items())}

    return {
        "set": which, "corpus": fingerprint(made), "drives": len(made),
        "files": sum(len(d.files) for d in made),
        "learned conventions": table(learned),
        "explicit rules": table([u for u in units if u.basis == RULE]),
        "combined": table(units),
        "learned, by format": by(lambda u: u.format),
        "learned, by files in the Drive": by(lambda u: _size(u.files)),
        "learned, by property": by(lambda u: u.property),
        "learned, found by how the mistake looks": _count(u for u in learned if u.deviation),
        "learned, flagged though on purpose": _count(
            u for u in learned if not u.deviation and u.note),
        "learned, flagged for no reason": sum(
            u.flagged and not u.deviation and not u.note for u in learned),
        "rest": dict(sorted(rest.items())),
        "by Drive: right, wrong, missed": {
            part: {d.spec.name: _counts(u for u in units if u.drive == d.spec.name
                                        and (part == "combined" or u.basis == LEARNED))
                   for d in made}
            for part in ("learned conventions", "combined")},
    }, units  # fmt: skip


def _counts(units: Iterable[Unit]) -> list[int]:
    of = Counter((u.deviation, u.flagged) for u in units)
    return [of[True, True], of[False, True], of[True, False]]


def compare(old: dict[str, Any], new: dict[str, Any]) -> str:
    """How much the second is better, with 95% intervals. Both saw the same Drives, so whole
    Drives are drawn with replacement, and each brings its results from both."""
    if old["corpus"] != new["corpus"]:
        raise SystemExit("These are results of two different sets")
    lines = []
    for part in ("learned conventions", "combined"):
        pairs = list(zip(*(r["by Drive: right, wrong, missed"][part].values()
                           for r in (old, new)), strict=True))  # fmt: skip
        for name, other in (("precision", 1), ("recall", 2)):

            def gain(drawn: list[Any], other: int = other) -> float:
                shares = []
                for side in (0, 1):
                    right = sum(p[side][0] for p in drawn)
                    shares.append(right / max(right + sum(p[side][other] for p in drawn), 1))
                return shares[1] - shares[0]

            r = random.Random(1)
            drawn = sorted(gain(r.choices(pairs, k=len(pairs))) for _ in range(2000))
            lines.append(f"{part}, {name}: {gain(pairs) * 100:+.1f} points "
                         f"({drawn[50] * 100:+.1f} to {drawn[1949] * 100:+.1f})")  # fmt: skip
    return "\n".join(lines)


def show(result: dict[str, Any]) -> str:
    def shown(share: float | None) -> str:
        return "-" if share is None else f"{share:.1%}"

    lines = [f"{result['set']}: {result['drives']} Drives, {result['files']} files", "",
             f"{'':<24}units    tp    fp    fn  precision  recall     f1"]  # fmt: skip
    rows = [(k, result[k]) for k in ("learned conventions", "explicit rules", "combined")]
    for title in ("learned, by format", "learned, by files in the Drive", "learned, by property"):
        rows += [("", None), *result[title].items()]
    for name, r in rows:
        lines.append("" if r is None else (
            f"{name:<22}{r['units']:7}{r['tp']:6}{r['fp']:6}{r['fn']:6}  "
            f"{shown(r['precision']):>9}{shown(r['recall']):>8}{shown(r['f1']):>7}"
            + (f"   95%: {r['precision interval']} {r['recall interval']}, not judged "
               f"{r['not judged']}, of the missed {r['missed and not judged']}"
               if "not judged" in r else "")))  # fmt: skip
    for title in ("learned, found by how the mistake looks", "learned, flagged though on purpose"):
        lines += ["", title]
        lines += [f"  {k:<40}{v['flagged']:4} of {v['cases']:4}" for k, v in result[title].items()]
    lines += ["", f"flagged for no reason: {result['learned, flagged for no reason']}"]
    return "\n".join(lines + [f"{k}: {v}" for k, v in result["rest"].items()])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Measure drivenorm on untidy made-up Drives.")
    p.add_argument("--set", choices=list(mixed_corpus.WORDS), default="mixed-development")
    p.add_argument("--save", action="store_true", help="write the results")
    p.add_argument("--check", action="store_true", help="fail if a saved number changed")
    p.add_argument("--out", type=Path, help="write the results to this file")
    p.add_argument("--compare", type=Path, nargs=2, metavar=("OLD", "NEW"))
    args = p.parse_args(argv)
    if args.compare:
        print(compare(*(json.loads(path.read_text("utf-8")) for path in args.compare)))
        return 0
    start = time.perf_counter()
    result = json.loads(json.dumps(measure(args.set)[0]))
    print(show(result) + f"\n\n{time.perf_counter() - start:.1f} seconds")
    path = args.out or RESULTS / f"{args.set}.json"
    if args.save or args.out:
        path.write_text(json.dumps(result, indent=1) + "\n", "utf-8")
    if args.check:
        if json.loads(path.read_text("utf-8")) != result:
            print(f"The results differ from {path.name}", file=sys.stderr)
            return 1
        print(f"The same as {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
