"""A person's own rules, read from TOML. There are none until they write some.

Rules outrank the baseline, so a habit that most files share can still be wrong.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from drivenorm.colors import GOOGLE_PALETTE
from drivenorm.features import CHECKS, COLOR, FEATURES, KINDS_WITH
from drivenorm.text import PATTERNS

KINDS = ("doc", "sheet", "slide")
PALETTE_WORD = "google palette"
FONTS = frozenset({"font", "font of empty cells"})


class RulesError(ValueError):
    """The rules file says something this tool cannot use."""


@lru_cache(maxsize=4096)
def _pattern(pattern: str) -> re.Pattern[str]:
    return re.compile(".*".join(map(re.escape, pattern.split("*"))), re.S)


def matches(text: str, pattern: str) -> bool:
    """``*`` stands for anything. Every other character, also [ and ?, is itself."""
    return _pattern(pattern).fullmatch(text) is not None


def inside(path: str, pattern: str) -> bool:
    """Is this file at ``pattern``, or in a folder that fits it?"""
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

    def applies(self, kind: str, path: str) -> bool:
        return kind in self.kinds and inside(path, self.path)

    @property
    def narrowness(self) -> int:
        """A longer path stands for a smaller part of the Drive."""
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

    def covers(self, path: str, check: str) -> bool:
        return inside(path, self.path) and (not self.features or check in self.features)


@dataclass(frozen=True)
class Settings:
    min_files: int = 10  # fewer files than this is "not enough to judge"
    min_folder_files: int = 5  # the same, for one folder or one category of names
    norm_share: float = 0.6  # a norm needs this share of the files
    rare_share: float = 0.1  # a value is unusual when no more than this share uses it
    folder_share: float = 0.8  # a folder's name style, or a category's home, needs this share


@dataclass
class Rules:
    rules: list[Rule] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    exemptions: list[Exemption] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)

    def find(self, kind: str, path: str, feature: str) -> list[Rule]:
        """The rules for one feature of one file. "Only these values" for a part of the
        Drive replaces what is said about a larger part."""
        found = [r for r in self.rules if r.feature == feature and r.applies(kind, path)]
        settled = [r for r in found if r.allowed is not None]
        if not settled:
            return found
        # Of two parts of the same size that overlap, the one written last counts.
        closest = max(reversed(settled), key=lambda r: r.narrowness)
        return [
            r for r in found
            if r.path == closest.path
            or (r.allowed is None and r.narrowness >= closest.narrowness)
        ]  # fmt: skip

    def exempt(self, path: str, check: str = "") -> bool:
        """Is this check off for this path? Without a check: are all of them off?"""
        return any(e.covers(path, check) for e in self.exemptions)

    def without_files(self, files: list[tuple[str, str]]) -> list[str]:
        """Paths and names in the rules that fit none of these (path, name) pairs. Often
        that is a typing mistake, and the rule would do nothing without a word."""
        paths = [e.path for e in self.exemptions] + [r.path for r in self.rules]
        idle = [p for p in dict.fromkeys(paths) if not any(inside(path, p) for path, _ in files)]
        names = dict.fromkeys(p.name for p in self.places)
        return idle + [n for n in names if not any(matches(name, n) for _, name in files)]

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
    "name numbering": "|".join(re.escape(v) for v in ("#1", "- 1", "(1)", "1")),
}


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
    keys = {"feature", "kinds", "allowed", "forbidden", "level", "advice", "path"}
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
    if PALETTE_WORD in forbidden:
        raise RulesError(f"{what}: {PALETTE_WORD!r} can only be allowed, not forbidden")
    allowed = None if allowed is None else tuple(_same(feature, v) for v in allowed)
    forbidden = tuple(_same(feature, v) for v in forbidden)
    for value in (*(allowed or ()), *forbidden):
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
    )


def _settings(raw: Any) -> Settings:
    defaults = Settings()
    raw = _table(raw, set(defaults.__dict__), "settings")
    for name, value in raw.items():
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


def _contradictions(rules: list[Rule]) -> None:
    """Two rules for the same files that no value can satisfy, or that disagree on one."""
    groups: dict[tuple[str, str, str], list[Rule]] = {}
    for rule in rules:
        for kind in rule.kinds:
            groups.setdefault((rule.feature, kind, rule.path), []).append(rule)
    for (feature, kind, path), group in groups.items():
        allowed = [_expand(feature, r.allowed) for r in group if r.allowed is not None]
        # What a larger part of the Drive allows can be forbidden in this one, but not all of it.
        wider = [
            r for (f, k, p), rs in groups.items()
            if (f, k) == (feature, kind) and p != path and inside(path, p)
            for r in rs if r.allowed
        ]  # fmt: skip
        closest = max(wider, key=lambda r: r.narrowness, default=None)
        none_left = not allowed and closest and all(
            any(r.breaks(v) for r in group) for v in _expand(feature, closest.allowed)
        )  # fmt: skip
        named = {v for r in group for v in r.allowed or ()}
        clash = any(r.breaks(v) for r in group if r.allowed is None for v in named)
        nothing_left = len(allowed) > 1 and any(allowed) and not set.intersection(*allowed)
        if clash or nothing_left or none_left:
            place = "" if path == "*" else f" in {path}"
            raise RulesError(f"the rules for '{feature}' of a {kind}{place} contradict each other")


def _expand(feature: str, values: tuple[str, ...] | None) -> set[str]:
    values = tuple(v.casefold() if feature in FONTS else v for v in values or ())
    return set(values) | (set(GOOGLE_PALETTE) if PALETTE_WORD in values else set())


def parse_rules(text: str) -> Rules:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise RulesError(str(error)) from error
    _table(data, {"settings", "rule", "place", "exempt"}, "rules file")
    settings = _settings(data.get("settings", {}))
    rules = [_rule(r) for r in _tables(data.get("rule", []), "rule")]
    _contradictions(rules)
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
        lines += ["[settings]", *(f"{k} = {v}" for k, v in rules.settings.__dict__.items()), ""]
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
