"""A person's own rules, read from TOML. There are none until they write some.

Rules outrank the baseline, so a habit that most files share can still be wrong.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from drivenorm.colors import GOOGLE_PALETTE, nearest
from drivenorm.conflicts import TooTangled, find_path
from drivenorm.features import CHECKS, COLOR, FEATURES, KINDS_WITH, PRESENCE
from drivenorm.text import GLUED, PATTERNS

KINDS = ("doc", "sheet", "slide")
PALETTE_WORD = "google palette"
FONTS = frozenset({"font", "font of empty cells"})
ID = "id:"  # a path "id:1AbC..." is one folder or file, whatever it is called
# Every file with content has one of these, so "none allowed" could never be met.
ALWAYS = frozenset({"font", "body text size", "text size", "line spacing", "row height",
                    "name style"})  # fmt: skip


class RulesError(ValueError):
    """The rules file says something this tool cannot use."""


@lru_cache(maxsize=4096)
def _pattern(pattern: str) -> re.Pattern[str]:
    return re.compile(".*".join(map(re.escape, pattern.split("*"))), re.S)


def matches(text: str, pattern: str) -> bool:
    """``*`` stands for anything. Every other character, also [ and ?, is itself."""
    return _pattern(pattern).fullmatch(text) is not None


def inside(path: str, pattern: str, ids: Sequence[str] = ()) -> bool:
    """Is this file at ``pattern``, or in a folder that fits it? ``ids`` are those of the
    file and of the folders around it, the nearest first."""
    if pattern.startswith(ID):
        return pattern.removeprefix(ID) in ids
    return matches(path, pattern) or matches(path, f"{pattern}/*")


@dataclass(frozen=True)
class Rule:
    feature: str
    kinds: tuple[str, ...] = KINDS
    level: str = "fix"  # "fix" (clearly wrong) or "review" (a person decides)
    advice: str = ""
    allowed: tuple[str, ...] | None = None  # only these pass
    forbidden: tuple[str, ...] = ()  # or: only these fail
    path: str = "*"
    use: str = ""  # what to write instead of what is forbidden

    def applies(self, kind: str, path: str, ids: Sequence[str] = ()) -> bool:
        return kind in self.kinds and inside(path, self.path, ids)

    def narrowness(self, ids: Sequence[str] = ()) -> int:
        """A longer path stands for a smaller part of the Drive. An ID was chosen for one
        folder, so it comes before every path, and the ID of a nearer folder comes first."""
        if self.path.startswith(ID):
            wanted = self.path.removeprefix(ID)
            return 1_000_000 - (list(ids).index(wanted) if wanted in ids else 0)
        return len(self.path.replace("*", ""))

    def breaks(self, value: str) -> bool:
        if self.feature in FONTS:  # Google and Word take a font by its name in any case
            value = value.casefold()
            named = {v.casefold() for v in self.allowed or self.forbidden}
            return (value in named) == (self.allowed is None)
        if self.allowed is None:
            return value in self.forbidden
        if value in self.allowed:
            return False
        return not (PALETTE_WORD in self.allowed and value in GOOGLE_PALETTE)


@dataclass(frozen=True)
class Place:
    """Files with names like ``name`` belong in folders like ``folder``."""

    name: str
    folder: str


@dataclass(frozen=True)
class Exemption:
    path: str
    features: tuple[str, ...] = ()  # empty: every check, and the file leaves the baseline

    def covers(self, path: str, check: str, ids: Sequence[str] = ()) -> bool:
        return inside(path, self.path, ids) and (not self.features or check in self.features)


@dataclass(frozen=True)
class Settings:
    min_files: int = 10  # fewer files than this is "not enough to judge"
    min_folder_files: int = 5  # the same, for one folder or one category of names
    norm_share: float = 0.6  # a norm needs this share of the files
    rare_share: float = 0.1  # a value is unusual when no more than this share uses it
    folder_share: float = 0.8  # a folder's name style, or a category's home, needs this share
    learn_since: str = ""  # files last changed before this day are checked, but set no norm


@dataclass
class Rules:
    rules: list[Rule] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    exemptions: list[Exemption] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)

    def find(self, kind: str, path: str, feature: str, ids: Sequence[str] = ()) -> list[Rule]:
        """The rules in force for one feature of one file."""
        applying = [r for r in self.rules if r.feature == feature and r.applies(kind, path, ids)]
        return in_force(applying, ids)

    def exempt(self, path: str, check: str = "", ids: Sequence[str] = ()) -> bool:
        """Is this check off for this path? Without a check: are all of them off?"""
        return any(e.covers(path, check, ids) for e in self.exemptions)

    def refuse_if_stuck(self, kind: str, path: str, ids: Sequence[str]) -> None:
        """Rules by path were compared when they were read. Where the folder of an ID lies
        is only known now, so a file that no value can satisfy may turn up here."""
        if any(r.path.startswith(ID) for r in self.rules):
            for feature in {r.feature for r in self.rules}:
                rules = self.find(kind, path, feature, ids)
                if not self.exempt(path, feature, ids) and nothing_left(rules):
                    raise RulesError(_no_value(feature, kind, path, rules))

    def without_files(self, files: list[tuple[str, str, Sequence[str]]]) -> list[str]:
        """Paths and names in the rules that fit none of these (path, name, IDs). Often
        that is a typing mistake, and the rule would do nothing without a word."""
        idle = [p for p in self.paths if not any(inside(path, p, ids) for path, _, ids in files)]
        names = dict.fromkeys(p.name for p in self.places)
        return idle + [n for n in names if not any(matches(name, n) for _, name, _ in files)]

    @property
    def paths(self) -> list[str]:
        paths = [e.path for e in self.exemptions] + [r.path for r in self.rules]
        return list(dict.fromkeys(paths))

    @property
    def fingerprint(self) -> str:
        """The same for the same rules, however the file is laid out."""
        return hashlib.sha256(to_toml(self).encode()).hexdigest()[:12]


_LABEL = {name: "|".join(re.escape(label) for label, _ in PATTERNS[name]) for name in PATTERNS}
_HEX = "#[0-9a-f]{6}"
# What a value of each feature looks like. A rule with any other value could never
# match, so it is refused rather than left to do nothing.
VALUES = {
    **_LABEL,
    "dash in name": _LABEL["dash"],
    "body text size": r"\d+(\.\d+)? pt",
    "text size": r"\d+(\.\d+)? pt",
    "line spacing": r"\d+(\.\d+)?|(exactly|at least) \d+(\.\d+)? pt",
    "row height": r"\d+ px",
    "bullet": r"level [1-9]: \S+",
    "link color": f"{_HEX}|no color set|{PALETTE_WORD}",
    **dict.fromkeys(COLOR, f"{_HEX}|{PALETTE_WORD}"),
    "name separator": "colon|dash with spaces",
    "name numbering": "|".join(re.escape(v) for v in ("#1", "- 1", "(1)", "1", "- #1", GLUED)),
}
# What a rule can name a replacement for. Of everything else there should just be none.
REPLACEABLE = frozenset(FEATURES) - frozenset(PRESENCE) - {"name style"} | {"box symbol"}


def _table(raw: Any, allowed: set[str], what: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise RulesError(f"{what} must be a table")
    unknown = set(raw) - allowed
    if unknown:
        raise RulesError(f"{what}: unknown setting {', '.join(sorted(unknown))}")
    return raw


def _tables(raw: Any, what: str) -> list[Any]:
    if not isinstance(raw, list):
        raise RulesError(f"write {what} with two brackets on each side: [[{what}]]")
    return raw


def _text(raw: Any, what: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise RulesError(f"{what} must be a text")
    return raw


def _texts(raw: Any, what: str) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise RulesError(f"{what} must be a list of texts")
    return tuple(_text(v, f"every item of {what}") for v in raw)


def _check(name: str, known: dict[str, str]) -> str:
    if name not in known:
        raise RulesError(f"unknown feature {name!r}. Run drivenorm features to see them all")
    return name


def _path(raw: Any, what: str) -> str:
    """``Reports``, ``/Reports/`` and ``Reports/*`` are the same folder."""
    path = _text(raw, what).strip().strip("/")
    return _text(path.removesuffix("/*").rstrip("/"), what)


def _same(feature: str, value: str) -> str:
    """A value the way the readers write it: 1.0 is 1, 11.0 pt is 11 pt, #ABCDEF is #abcdef."""
    if value.startswith("#") and feature in {*COLOR, "link color"}:
        return value.lower()
    if feature in ("line spacing", "body text size", "text size"):
        return re.sub(r"^(\d+)(?:\.0+|(\.\d*?[1-9])0+)(?= pt$|$)", r"\1\2", value)
    return value


def _rule(raw: Any) -> Rule:
    keys = {"feature", "kinds", "allowed", "forbidden", "level", "advice", "path", "use"}
    raw = _table(raw, keys, "rule")
    feature = _check(_text(raw.get("feature"), "rule: feature"), FEATURES)
    what = f"rule '{feature}'"
    if ("allowed" in raw) == ("forbidden" in raw):
        raise RulesError(f"{what}: give either allowed or forbidden")
    kinds = _texts(raw.get("kinds", list(KINDS)), f"{what}: kinds")
    if not kinds or set(kinds) - set(KINDS):
        raise RulesError(f"{what}: kinds can be {', '.join(KINDS)}")
    having = KINDS_WITH.get(feature, KINDS)
    if "kinds" in raw and set(kinds) - set(having):
        raise RulesError(f"{what}: only files of the kind {' or '.join(having)} have it")
    if raw.get("level", "fix") not in ("fix", "review"):
        raise RulesError(f"{what}: level must be fix or review")
    allowed = _texts(raw["allowed"], f"{what}: allowed") if "allowed" in raw else None
    forbidden = _texts(raw.get("forbidden", []), f"{what}: forbidden")
    if allowed is None and not forbidden:
        raise RulesError(f"{what}: forbidden is empty, so the rule would do nothing")
    if raw.get("allowed") == [] and feature in ALWAYS:
        raise RulesError(
            f"{what}: there always is one, so a rule that allows none could never be met. "
            "List what is allowed"
        )
    if PALETTE_WORD in forbidden:
        raise RulesError(f"{what}: {PALETTE_WORD!r} can only be allowed, not forbidden")
    allowed = None if allowed is None else tuple(_same(feature, v) for v in allowed)
    forbidden = tuple(_same(feature, v) for v in forbidden)
    use = _same(feature, _text(raw["use"], f"{what}: use")) if "use" in raw else ""
    if use and (allowed is not None or feature not in REPLACEABLE):
        raise RulesError(
            f"{what}: use says what to write instead of what is forbidden"
            + ("" if feature in REPLACEABLE else ". This check can only have none")
        )
    if use == PALETTE_WORD:
        raise RulesError(f"{what}: use needs one color, such as #34a853")
    for value in (*(allowed or ()), *forbidden, *([use] if use else [])):
        if not re.fullmatch(VALUES.get(feature, "(?s).+"), value):
            raise RulesError(
                f"{what}: {value!r} is not a value this feature can have "
                f"(it looks like: {VALUES[feature].replace(chr(92), '')})"
            )
    return Rule(
        feature,
        tuple(k for k in KINDS if k in kinds),
        raw.get("level", "fix"),
        _text(raw["advice"], f"{what}: advice") if "advice" in raw else "",
        allowed,
        forbidden,
        _path(raw.get("path", "*"), f"{what}: path"),
        use,
    )


def _settings(raw: Any) -> Settings:
    defaults = Settings()
    raw = _table(raw, set(defaults.__dict__), "settings")
    since = raw.get("learn_since", "")
    try:
        if since and not re.fullmatch(r"\d{4}-\d\d-\d\d", since):
            raise ValueError
        date.fromisoformat(since or "2025-01-31")
    except (TypeError, ValueError):
        why = 'settings: learn_since must be a day in quotes, such as "2025-01-31"'
        raise RulesError(why) from None
    for name, value in raw.items():
        if name == "learn_since":
            continue
        whole = isinstance(getattr(defaults, name), int)
        if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)):
            raise RulesError(f"settings: {name} must be a {'whole ' if whole else ''}number")
        if not math.isfinite(value) or value <= 0 or (not whole and value > 1):
            limits = "1 or more" if whole else "above 0 and no more than 1"
            raise RulesError(f"settings: {name} must be {limits}")
    settings = Settings(**raw)
    if settings.rare_share >= settings.norm_share:
        raise RulesError("settings: rare_share must be smaller than norm_share")
    return settings


def in_force(applying: list[Rule], ids: Sequence[str] = ()) -> list[Rule]:
    """Of the rules that apply to a file, those that count. "Only these values" for a part
    of the Drive replaces what is said about a larger part."""
    settled = [r for r in applying if r.allowed is not None]
    if not settled:
        return applying
    # Of two parts of the same size that overlap, the one written last counts.
    closest = max(reversed(settled), key=lambda r: r.narrowness(ids))
    return [
        r for r in applying
        if r.path == closest.path
        or (r.allowed is None and r.narrowness(ids) >= closest.narrowness(ids))
    ]  # fmt: skip


def nothing_left(rules: list[Rule]) -> bool:
    """Do these rules, all in force for one file, forbid everything that they allow?
    An empty list of allowed values is a choice: there should be none."""
    lists = [_expand(r.feature, r.allowed) for r in rules if r.allowed is not None]
    if not any(lists):
        return False
    return all(any(r.breaks(v) for r in rules) for v in set[str].union(*lists))


def permitted(rules: list[Rule]) -> tuple[str, ...] | None:
    """What the rules in force for one file leave, in the person's own order. None: they
    only say what is forbidden, so what to use instead is not known."""
    lists = [r.allowed for r in rules if r.allowed is not None]
    if not lists:
        return None
    named = dict.fromkeys(v for values in lists for v in values)
    return tuple(v for v in named if v == PALETTE_WORD or not any(r.breaks(v) for r in rules))


def instead(rules: list[Rule], value: str, ids: Sequence[str] = ()) -> tuple[str, ...] | None:
    """What to use for ``value``, which one of these rules breaks. See ``permitted``. Of
    Google's colors that is the one that looks most like it."""
    # As everywhere, a smaller part of the Drive comes first, and then what was written last.
    for r in sorted(reversed(rules), key=lambda r: -r.narrowness(ids)):
        if r.use and r.breaks(value) and not any(other.breaks(r.use) for other in rules):
            return (r.use,)
    left = permitted(rules)
    if left and PALETTE_WORD in left and value.startswith("#"):
        colors = GOOGLE_PALETTE | {v for v in left if v.startswith("#")}
        fine = frozenset(c for c in colors if not any(r.breaks(c) for r in rules))
        return (nearest(value, fine),) if fine else left
    return left


def _no_value(feature: str, kind: str, path: str, rules: list[Rule]) -> str:
    said = [
        f"path '{r.path}' "
        + (f"allows only {_some(r.allowed)}" if r.allowed is not None
           else f"forbids {_some(r.forbidden)}")
        for r in rules
    ]  # fmt: skip
    return (
        f"the rules for '{feature}' of a {kind} contradict each other: they leave no value for "
        f"a file such as '{path}', because {'; '.join(said)}. Change one of them, or "
        "settle it with a rule or an exemption for the part where they meet (* can be used)"
    )


def _some(values: tuple[str, ...]) -> str:
    more = f" and {len(values) - 5} more" if len(values) > 5 else ""
    return (", ".join(values[:5]) or "nothing") + more


def _contradictions(rules: list[Rule], exemptions: list[Exemption]) -> None:
    """Refuse rules that disagree on a value for one path, or that leave no value somewhere."""
    for feature in dict.fromkeys(r.feature for r in rules):
        looked_at = []
        for kind in KINDS:
            mine = [r for r in rules if r.feature == feature and kind in r.kinds]
            if mine and mine not in looked_at:
                looked_at.append(mine)
                _one_feature(feature, kind, mine, exemptions)


def _one_feature(feature: str, kind: str, rules: list[Rule], exemptions: list[Exemption]) -> None:
    for path in dict.fromkeys(r.path for r in rules):
        group = [r for r in rules if r.path == path]
        named = {v for r in group for v in (*(r.allowed or ()), *([r.use] if r.use else []))}
        for v in {v for r in group for v in r.forbidden}:
            uses = {r.use for r in group if r.use and v in r.forbidden}
            if len(uses) > 1:
                raise RulesError(
                    f"the rules for '{feature}' of a {kind} contradict each other: for {v} they "
                    f"say to use {' and '.join(sorted(uses))}"
                )
        lists = [r.allowed for r in group if r.allowed is not None]
        clash = any(r.breaks(v) for r in group if r.allowed is None for v in named) or any(
            r.breaks(o.use) for r in group if r.allowed is not None for o in group if o.use
        )
        if clash or (any(lists) and not all(lists)):
            place = "" if path == "*" else f" in {path}"
            raise RulesError(f"the rules for '{feature}' of a {kind}{place} contradict each other")
        # Where a folder given by its ID lies is not known here. What holds everywhere is.
        everywhere = in_force([r for r in rules if r.path in ("*", path)], [path.removeprefix(ID)])
        if path.startswith(ID) and nothing_left(everywhere):
            raise RulesError(_no_value(feature, kind, path, everywhere))

    allowed = {v for r in rules for v in _expand(feature, r.allowed)}
    matter = [
        r for r in rules
        if not r.path.startswith(ID)
        and (r.allowed is not None or any(r.breaks(v) for v in allowed))
    ]  # fmt: skip
    free = [e.path for e in exemptions if e.covers(e.path, feature) and not e.path.startswith(ID)]
    patterns = list(dict.fromkeys([r.path for r in matter] + free))

    def applying(fitting: frozenset[int]) -> list[Rule]:
        here = {patterns[n] for n in fitting}
        return [] if here & set(free) else in_force([r for r in matter if r.path in here])

    if not any(r.allowed for r in matter):
        return
    try:
        where = find_path(patterns, lambda fitting: nothing_left(applying(fitting)))
    except TooTangled as error:
        raise RulesError(
            f"the rules for '{feature}' have too many paths with * that overlap to make sure "
            "that they leave a value everywhere. Use fewer, or plain folder paths"
        ) from error
    if where is not None:
        here = [n for n, p in enumerate(patterns) if inside(where, p)]
        raise RulesError(_no_value(feature, kind, where, applying(frozenset(here))))


def _expand(feature: str, values: tuple[str, ...] | None) -> set[str]:
    values = tuple(v.casefold() if feature in FONTS else v for v in values or ())
    if PALETTE_WORD in values:
        return (set(values) - {PALETTE_WORD}) | GOOGLE_PALETTE
    return set(values)


def parse_rules(text: str) -> Rules:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise RulesError(str(error)) from error
    _table(data, {"settings", "rule", "place", "exempt"}, "rules file")
    settings = _settings(data.get("settings", {}))
    rules = [_rule(r) for r in _tables(data.get("rule", []), "rule")]
    places, exemptions = [], []
    for raw in _tables(data.get("place", []), "place"):
        raw = _table(raw, {"name", "folder"}, "place")
        folder = _text(raw.get("folder"), "place: folder").strip("/")
        places.append(Place(_text(raw.get("name"), "place: name"), _text(folder, "place: folder")))
    for raw in _tables(data.get("exempt", []), "exempt"):
        raw = _table(raw, {"path", "features"}, "exempt")
        names = _texts(raw.get("features", []), "exempt: features")
        if "features" in raw and not names:
            raise RulesError("exempt: features is empty. Leave it out to exempt a file from all")
        path = _path(raw.get("path"), "exempt: path")
        exemptions.append(Exemption(path, tuple(_check(n, CHECKS) for n in names)))
    _contradictions(rules, exemptions)
    return Rules(rules, places, exemptions, settings)


def load_rules(path: Path) -> Rules:
    """The person's rules, or no rules at all when they have not written any."""
    if not path.exists():
        return Rules()
    try:
        return parse_rules(path.read_text("utf-8-sig"))
    except RulesError as error:
        raise RulesError(f"{path}: {error}") from error


def to_toml(rules: Rules) -> str:
    def quote(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)  # valid TOML for texts and lists of them

    lines: list[str] = []
    if rules.settings != Settings():
        said = {k: v for k, v in rules.settings.__dict__.items() if v != ""}
        lines += ["[settings]", *(f"{k} = {quote(v)}" for k, v in said.items()), ""]
    for rule in rules.rules:
        lines += ["[[rule]]", f"feature = {quote(rule.feature)}"]
        if rule.kinds != KINDS:
            lines.append(f"kinds = {quote(list(rule.kinds))}")
        if rule.path != "*":
            lines.append(f"path = {quote(rule.path)}")
        if rule.allowed is not None:
            lines.append(f"allowed = {quote(list(rule.allowed))}")
        else:
            lines.append(f"forbidden = {quote(list(rule.forbidden))}")
        if rule.use:
            lines.append(f"use = {quote(rule.use)}")
        lines.append(f"level = {quote(rule.level)}")
        if rule.advice:
            lines.append(f"advice = {quote(rule.advice)}")
        lines.append("")
    for place in rules.places:
        lines += ["[[place]]", f"name = {quote(place.name)}", f"folder = {quote(place.folder)}", ""]
    for exemption in rules.exemptions:
        lines += ["[[exempt]]", f"path = {quote(exemption.path)}"]
        if exemption.features:
            lines.append(f"features = {quote(list(exemption.features))}")
        lines.append("")
    return "\n".join(lines)
