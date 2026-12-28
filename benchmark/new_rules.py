"""The checks that came after rules_corpus.py was locked: are rules about them carried out?

    python -m benchmark.new_rules                      the development set
    python -m benchmark.new_rules --set new-holdout    the held-out set
    python -m benchmark.new_rules --save | --check     as in benchmark.run

Each file gets one case for each check that its type can have: something that breaks the rule,
or something that only looks like it. The key is what a person would say. So cases that the tool
is known not to see are in it, and count as missed. The making of the files does not use
drivenorm; only the scoring reads its report.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchmark.corpus import CUSTOM, PICKER, Drive
from benchmark.run import RESULTS, Unit, fingerprint, rates, run_tool

LOCK = Path(__file__).parent / "new-rules-holdout.lock.json"
DEVELOPMENT = ("1", 12)  # seed, Drives
FILES = 30
WORDS = {
    "new-development": {
        "nouns": ("kettle", "apron", "ladle", "oven", "tray", "pantry"),
        "tabs": ("Notes", "Draft", "Sources", "Copy", "Tab 2"),
        "headings": ("Number of portions", "Preparation time", "Temperature (°C)"),
        "fonts": ("Georgia", "Arial"),
    },
    "new-holdout": {
        "nouns": ("violin", "score", "stage", "répétition", "tuner", "lobby", "cello"),
        "tabs": ("Part I", "Part II", "Appendix", "Old", "Untitled tab", "Résumé"),
        "headings": ("Rehearsal location", "Instruments required", "Confirmed by management",
                     "Durée totale (min)"),
        "fonts": ("Garamond", "Times New Roman"),
    },
}  # fmt: skip
DOC, SHEET, SLIDES = "Google Doc", "Google Sheet", "Google Slides"
RULES = {
    "several tab names": None, "heading without text": [], "separator": [], "typed bullet": [],
    "unresolved color": [], "narrow column": [], "import comment": [],
    "bullet color": ["google palette"], "link without underline": [],
}  # fmt: skip


@dataclass
class RawFile:
    id: str
    name: str
    folder: str
    format: str
    raw: Any
    comments: list[dict[str, Any]] = field(default_factory=list)
    unread: bool = False
    cases: dict[str, tuple[bool, str]] = field(default_factory=dict)  # check -> (breaks, case)


@dataclass
class RawSpec:
    name: str
    files: int


def rgb(color: str) -> dict[str, Any]:
    parts = zip(("red", "green", "blue"), bytes.fromhex(color[1:]), strict=True)
    return {"rgbColor": {k: v / 255 for k, v in parts if v}}


def build(which: str, seed: str, drives: int) -> list[Drive]:
    out = []
    for n in range(drives):
        r = random.Random(f"{which}/{seed}/{n}")
        words = WORDS[which]
        allowed = r.sample(words["tabs"], 2)
        level = r.choice(("fix", "review"))
        lines = []
        for check, values in RULES.items():
            values = allowed if values is None else values
            lines += ["[[rule]]", f'feature = "{check}"', f'level = "{level}"',
                      f"allowed = {json.dumps(values, ensure_ascii=False)}", ""]  # fmt: skip
        files = [_Maker(r, words, allowed).file(f"{which[4:7]}-{n:02}-{k:02}-file", k)
                 for k in range(FILES)]  # fmt: skip
        out.append(Drive(RawSpec(f"{n + 1:02}", FILES), "\n".join(lines), files))  # type: ignore[arg-type]
    return out


class _Maker:
    def __init__(self, r: random.Random, words: dict[str, Any], tabs: list[str]) -> None:
        self.r, self.words, self.allowed = r, words, tabs
        self.cases: dict[str, tuple[bool, str]] = {}

    def file(self, fid: str, n: int) -> RawFile:
        fmt = self.r.choice((DOC, DOC, SHEET, SLIDES))
        make = {DOC: self.doc, SHEET: self.sheet, SLIDES: self.slides}[fmt]
        f = RawFile(fid, f"File #{n + 1}", "Notes", fmt, None)
        f.raw = make(f)
        f.cases = self.cases
        return f

    def pick(self, check: str, bad: tuple[str, ...], good: tuple[str, ...]) -> str:
        """Half of the files break the rule."""
        broken = self.r.random() < 0.5
        case = self.r.choice(bad if broken else good)
        self.cases[check] = (broken, case)
        return case

    def say(self) -> str:
        a, b = self.r.sample(self.words["nouns"], 2)
        return f"The {a} is near the {b}"

    # -- a document --

    def paragraph(self, text: str, kind: str = "NORMAL_TEXT", *, style: Any = None,
                  look: Any = None, elements: Any = None) -> dict[str, Any]:  # fmt: skip
        run = {"textRun": {"content": text + "\n", "textStyle": style or {}}}
        shape = {"namedStyleType": kind, **(look or {})}
        return {"paragraph": {"elements": [*(elements or []), run], "paragraphStyle": shape}}

    def table(self, *cells: str) -> dict[str, Any]:
        return {"table": {"tableRows": [{"tableCells": [
            {"content": [self.paragraph(c)]} for c in cells]}]}}  # fmt: skip

    def doc(self, f: RawFile) -> Any:
        r = self.r
        blocks: list[list[dict[str, Any]]] = [[self.paragraph(self.say() + ".")] for _ in range(4)]

        case = self.pick(
            "heading without text",
            ("nothing", "spaces", "a line", "a picture", "typed dashes"),
            ("words", "one word", "words after a picture"),
        )
        kind = f"HEADING_{r.randint(1, 4)}"
        picture = {"inlineObjectElement": {"inlineObjectId": "kix.1"}}
        blocks.append([{
            "nothing": self.paragraph("", kind), "spaces": self.paragraph("   ", kind),
            "a line": self.paragraph("", kind, elements=[{"horizontalRule": {}}]),
            "a picture": self.paragraph("", kind, elements=[picture]),
            "typed dashes": self.paragraph("-" * r.randint(5, 40), kind),
            "words": self.paragraph(self.say(), kind),
            "one word": self.paragraph(r.choice(self.words["nouns"]), kind),
            "words after a picture": self.paragraph(self.say(), kind, elements=[picture]),
        }[case]])  # fmt: skip

        clean = ("Google's own line", "a place to write in", "a table with two empty cells",
                 "a table with words", "two dashes")  # fmt: skip
        if case == "typed dashes":  # a dividing line as well, so the two go together
            self.cases["separator"] = (True, "typed dashes in a heading")
        else:
            case = self.pick("separator", ("a border below", "a border above words",
                                           "an empty table", "typed signs"), clean)  # fmt: skip
            border = {"width": {"magnitude": r.choice((0.5, 1, 2.25)), "unit": "PT"}}
            sign = r.choice("-=*~_"[:4])
            blocks.append([{
                "a border below": self.paragraph("", look={"borderBottom": border}),
                "a border above words": self.paragraph(self.say(), look={"borderTop": border}),
                "an empty table": self.table(""),
                "typed signs": self.paragraph(
                    r.choice((sign * r.randint(3, 50), " ".join(sign * 3)))),
                "Google's own line": self.paragraph("", elements=[{"horizontalRule": {}}]),
                "a place to write in": self.paragraph("_" * r.randint(5, 30)),
                "a table with two empty cells": self.table("", ""),
                "a table with words": self.table(self.say()),
                "two dashes": self.paragraph(f"{self.say()} -- {self.say().lower()}"),
            }[case]])  # fmt: skip

        blocks.append(self.typed(lambda text, in_list: (
            self.paragraph(text) if not in_list else self.listed(text, None))))  # fmt: skip
        color, case = self.color_of_bullet()
        blocks.append([self.listed(self.say(), {"color": rgb(color)} if color else None)])
        underlined = self.pick("link without underline", ("a link without a line",),
                               ("a link with a line", "colored text"))  # fmt: skip
        style: dict[str, Any] = {"foregroundColor": {"color": rgb("#1155cc")}}
        if underlined != "colored text":
            style["link"] = {"url": "https://example.test/"}
        if underlined == "a link with a line":
            style["underline"] = True
        blocks.append([self.paragraph(self.say(), style=style)])
        case = self.pick("unresolved color", ("a color set to nothing",),
                         ("no color of its own", "black"))  # fmt: skip
        blocks.append([self.paragraph(self.say(), style={
            "a color set to nothing": {"foregroundColor": {}}, "no color of its own": {},
            "black": {"foregroundColor": {"color": {"rgbColor": {}}}},
        }[case])])  # fmt: skip

        r.shuffle(blocks)
        # A sentence between two blocks, so that one typed line does not continue another.
        content = [p for block in blocks for p in (*block, self.paragraph(self.say() + "."))]
        normal = {"namedStyleType": "NORMAL_TEXT", "textStyle": {}}
        glyphs = [{"glyphSymbol": g} for g in "●○■"]
        lists = {"list": {"listProperties": {"nestingLevels": glyphs}}}
        body = {"body": {"content": content}, "lists": lists, "namedStyles": {"styles": [normal]}}
        case = self.pick("several tab names", ("another name for a tab",),
                         ("the names that the rule has",))  # fmt: skip
        titles = list(self.allowed)
        if case == "another name for a tab":
            others = [t for t in self.words["tabs"] if t not in titles]
            titles[r.randrange(2)] = r.choice(others)
        empty = {"body": {"content": [self.paragraph(self.say())]}}
        tabs = [{"tabProperties": {"title": t, "tabId": f"t.{n}"}, "documentTab": tab}
                for n, (t, tab) in enumerate(zip(titles, (body, empty), strict=True))]  # fmt: skip
        if r.random() < 0.5:  # one below the other
            tabs[0]["childTabs"] = [tabs.pop()]
        return {"tabs": tabs}

    def listed(self, text: str, color: Any) -> dict[str, Any]:
        p = self.paragraph(text)
        p["paragraph"]["bullet"] = {"listId": "list"} | (
            {"textStyle": {"foregroundColor": color}} if color else {})  # fmt: skip
        return p

    def color_of_bullet(self) -> tuple[str, str]:
        case = self.pick("bullet color", ("a custom color",), ("a color of the picker", "none"))
        chosen = {"a custom color": CUSTOM, "a color of the picker": PICKER, "none": ("",)}[case]
        return self.r.choice(chosen), case

    def typed(self, line: Callable[[str, bool], Any]) -> list[Any]:
        case = self.pick(
            "typed bullet",
            ("a bullet sign", "a square", "some dashes", "some stars", "one dash alone"),
            ("a real list", "a minus", "a dash inside", "a footnote star"),
        )
        sign = {"a bullet sign": self.r.choice("•●○"), "a square": self.r.choice("▪■□"[:2]),
                "some dashes": "-", "some stars": "*", "one dash alone": "-"}.get(case)  # fmt: skip
        if sign:
            gap = self.r.choice((" ", "  ", "\t"))
            count = 1 if case == "one dash alone" else self.r.randint(2, 4)
            return [line(f"{sign}{gap}{self.say()}", False) for _ in range(count)]
        return {
            "a real list": lambda: [line(self.say(), True) for _ in range(2)],
            "a minus": lambda: [line("- 5 degrees", False), line("-12 at night", False)],
            "a dash inside": lambda: [line(f"{self.say()} - {self.say().lower()}", False)],
            "a footnote star": lambda: [line(f"*{self.say()}", False)],
        }[case]()

    # -- a spreadsheet --

    def sheet(self, f: RawFile) -> Any:
        r = self.r
        case = self.pick("narrow column", ("a heading that is cut", "a wrapped word that is cut"),
                         ("wide enough", "wrapped and wide enough", "runs on over empty cells",
                          "turned"))  # fmt: skip
        long = r.choice(self.words["headings"])
        width = {"a heading that is cut": r.randint(30, 60), "a wrapped word that is cut": 25,
                 "wide enough": 320, "wrapped and wide enough": 130, "turned": 30,
                 "runs on over empty cells": 60}[case]  # fmt: skip
        look: dict[str, Any] = {
            "textFormat": {"fontFamily": self.words["fonts"][0], "fontSize": 10}
        }
        if "wrapped" in case:
            look["wrapStrategy"] = "WRAP"
        if case == "turned":
            look["textRotation"] = {"angle": 90}

        def cell(text: str, form: Any = None) -> dict[str, Any]:
            plain = {"textFormat": {"fontFamily": self.words["fonts"][0], "fontSize": 10}}
            return {"formattedValue": text, "effectiveValue": {"stringValue": text},
                    "effectiveFormat": form or plain}  # fmt: skip

        empty = {"effectiveFormat": {"textFormat": {"fontFamily": self.words["fonts"][0]}}}
        open_ = case == "runs on over empty cells"
        head = [cell("Name"), cell(long, look), *([empty, empty, empty] if open_ else []),
                cell("Note")]  # fmt: skip
        rows = [head]
        for _ in range(r.randint(4, 8)):
            rows.append([cell(r.choice(self.words["nouns"])), cell("4 of 5"),
                         *([empty, empty, empty] if open_ else []), cell("fine")])  # fmt: skip
        widths = [100, width, *([110] * 3 if open_ else []), 200]

        case = self.pick(
            "unresolved color",
            ("a theme color without a definition", "a theme color of Office"),
            ("a theme color of Google", "a color of its own"),
        )
        google, office = "#4285f4", r.choice(CUSTOM)
        colors = {"a theme color of Google": google, "a theme color of Office": office}
        theme = [{"colorType": "ACCENT1", "color": rgb(colors[case])}] if case in colors else []
        style = {"rgbColor": rgb("#ff0000")["rgbColor"]}
        if case != "a color of its own":
            style = {"themeColor": "ACCENT1"}
        look = {"textFormat": {"fontFamily": self.words["fonts"][0], "fontSize": 10,
                               "foregroundColorStyle": style}}  # fmt: skip
        if r.random() < 0.5:
            look = {"textFormat": {"fontFamily": self.words["fonts"][0], "fontSize": 10},
                    "backgroundColorStyle": style}  # fmt: skip
        rows[r.randrange(1, len(rows))][0]["effectiveFormat"] = look

        case = self.pick("import comment", ("left by the import", "left by the import, longer"),
                         ("of a person", "settled", "none"))  # fmt: skip
        said = {"left by the import": "Imported from Microsoft Excel",
                "left by the import, longer": "Comment imported from Microsoft Excel:\nCheck this",
                "of a person": "Is this from Excel?",
                "settled": "Imported from Microsoft Excel"}  # fmt: skip
        if case in said:
            f.comments = [{"content": said[case], "resolved": case == "settled",
                           "quotedFileContent": {"value": "4 of 5"}}]  # fmt: skip
        size = {"rowCount": len(rows), "columnCount": len(head)}
        props = {"sheetId": 0, "title": "Sheet1", "sheetType": "GRID", "gridProperties": size}
        data = {"rowData": [{"values": row} for row in rows],
                "columnMetadata": [{"pixelSize": w} for w in widths]}  # fmt: skip
        book = {"properties": {"spreadsheetTheme": {"themeColors": theme}},
                "sheets": [{"properties": props}]}  # fmt: skip
        return book, {"Sheet1": data}

    # -- slides --

    def slides(self, f: RawFile) -> Any:
        def line(text: str, in_list: bool = False, style: Any = None, color: str = ""
                 ) -> list[dict[str, Any]]:  # fmt: skip
            marker: dict[str, Any] = {}
            if in_list:
                marker = {"bullet": {"glyph": "●"}}
                if color:
                    marker["bullet"]["bulletStyle"] = {
                        "foregroundColor": {"opaqueColor": rgb(color)}
                    }
            return [{"paragraphMarker": marker},
                    {"textRun": {"content": text + "\n", "style": style or {}}}]  # fmt: skip

        parts = [[line(self.say())], self.typed(line)]
        color, _ = self.color_of_bullet()
        parts.append([line(self.say(), True, color=color)])
        case = self.pick("link without underline", ("a link without a line",),
                         ("a link with a line", "colored text"))  # fmt: skip
        style: dict[str, Any] = {"foregroundColor": {"opaqueColor": rgb("#1155cc")}}
        if case != "colored text":
            style["link"] = {"url": "https://example.test/"}
        if case == "a link with a line":
            style["underline"] = True
        parts.append([line(self.say(), style=style)])
        case = self.pick("unresolved color",
                         ("a theme color without a definition", "a theme color of Office"),
                         ("a theme color of Google", "a color of its own"))  # fmt: skip
        shade = {"themeColor": "ACCENT1"}
        if case == "a color of its own":
            shade = rgb("#ff0000")
        parts.append([line(self.say(), style={"foregroundColor": {"opaqueColor": shade}})])
        scheme = {"a theme color of Office": self.r.choice(CUSTOM),
                  "a theme color of Google": "#4285f4"}.get(case)  # fmt: skip
        colors = [{"type": "ACCENT1", "color": rgb(scheme)["rgbColor"]}] if scheme else []
        self.r.shuffle(parts)
        pages = []
        for n, part in enumerate(parts):
            shape = {
                "shapeType": "TEXT_BOX",
                "text": {"textElements": [e for p in part for e in p]},
            }
            pages.append({"objectId": f"s{n}", "slideProperties": {"masterObjectId": "m"},
                          "pageElements": [{"objectId": f"e{n}", "shape": shape}]})  # fmt: skip
        master = {"objectId": "m", "pageProperties": {"colorScheme": {"colors": colors}}}
        return {"slides": pages, "layouts": [], "masters": [master]}


def drives(which: str) -> list[Drive]:
    if which == "new-development":
        return build(which, *DEVELOPMENT)
    lock = json.loads(LOCK.read_text("utf-8"))
    made = build(which, lock["seed"], lock["drives"])
    if fingerprint(made) != lock["corpus"]:
        raise SystemExit("The held-out set changed after it was locked")
    return made


def measure(which: str) -> dict[str, Any]:
    made = drives(which)
    units: list[Unit] = []
    for d in made:

        def comments(google: Any, files: Any = d.files) -> None:
            google.said |= {f.id: f.comments for f in files}

        report = run_tool(d, prepare=comments)
        said = {(f["file_id"], f["feature"]) for f in report["findings"]
                if f["basis"] == "your rule"}  # fmt: skip
        for f in d.files:
            for check, (breaks, case) in sorted(f.cases.items()):  # type: ignore[attr-defined]
                found = (f.id, check) in said
                units.append(Unit(d.spec.name, FILES, f.format, check, breaks, found,
                                  "your rule", "", case, False))  # fmt: skip

    def by(key: Callable[[Unit], str]) -> dict[str, Any]:
        groups: dict[str, list[Unit]] = defaultdict(list)
        for u in units:
            groups[key(u)].append(u)
        return {k: rates(v) for k, v in sorted(groups.items())}

    return {
        "set": which, "corpus": fingerprint(made), "drives": len(made),
        "files": sum(len(d.files) for d in made), "all": rates(units),
        "by check": by(lambda u: u.property), "by format": by(lambda u: u.format),
        "by case": by(lambda u: f"{u.property}: {u.note}"),
    }  # fmt: skip


def show(result: dict[str, Any]) -> str:
    lines = [f"{result['set']}: {result['drives']} Drives, {result['files']} files", ""]
    lines.append(f"{'':<62}units   tp   fp   fn")
    for title in ("all", "by check", "by format", "by case"):
        groups = {"all": result["all"]} if title == "all" else result[title]
        lines += [f"{k:<62}{r['units']:5}{r['tp']:5}{r['fp']:5}{r['fn']:5}"
                  for k, r in groups.items()] + [""]  # fmt: skip
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Are rules about the newer checks carried out?")
    p.add_argument("--set", choices=list(WORDS), default="new-development")
    p.add_argument("--save", action="store_true", help="write the results")
    p.add_argument("--check", action="store_true", help="fail if a saved number changed")
    p.add_argument("--out", type=Path, help="write the results to this file")
    args = p.parse_args(argv)
    result = json.loads(json.dumps(measure(args.set)))
    print(show(result))
    path = args.out or RESULTS / f"{args.set.replace('new-', 'new-rules-')}.json"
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
