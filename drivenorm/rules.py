"""A person's own rules, read from TOML. There are none until they write some.

Rules outrank the baseline, so a habit that most files share can still be wrong.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from drivenorm.colors import GOOGLE_PALETTE
from drivenorm.features import FEATURES

KINDS = ("doc", "sheet", "slide")
PALETTE_WORD = "google palette"


class RulesError(ValueError):
    """The rules file says something this tool cannot use."""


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
        return kind in self.kinds and fnmatchcase(path, self.path)

    def breaks(self, value: str) -> bool:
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
    features: tuple[str, ...] = ()  # empty: everything

    def covers(self, path: str, feature: str) -> bool:
        return fnmatchcase(path, self.path) and (not self.features or feature in self.features)


@dataclass
class Settings:
    min_files: int = 10  # fewer files than this is "not enough to judge"
    min_folder_files: int = 5  # the same, for one folder
    norm_share: float = 0.6  # a norm needs this share of the files
    rare_share: float = 0.1  # a value is unusual when no more than this share uses it


@dataclass
class Rules:
    rules: list[Rule] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    exemptions: list[Exemption] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)

    def find(self, kind: str, path: str, feature: str) -> list[Rule]:
        return [r for r in self.rules if r.feature == feature and r.applies(kind, path)]

    def exempt(self, path: str, feature: str) -> bool:
        return any(e.covers(path, feature) for e in self.exemptions)


def _texts(raw: Any, what: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not all(isinstance(v, str) for v in raw):
        raise RulesError(f"{what} must be a list of texts")
    return tuple(raw)


def _known(raw: dict[str, Any], allowed: set[str], what: str) -> None:
    unknown = set(raw) - allowed
    if unknown:
        raise RulesError(f"{what}: unknown setting {', '.join(sorted(unknown))}")


def _feature(name: Any) -> str:
    if name not in FEATURES:
        raise RulesError(f"unknown feature {name!r}. Run drivenorm features to see them all")
    return str(name)


def _rule(raw: dict[str, Any]) -> Rule:
    feature = _feature(raw.get("feature"))
    what = f"rule '{feature}'"
    _known(raw, {"feature", "kinds", "allowed", "forbidden", "level", "advice", "path"}, what)
    if ("allowed" in raw) == ("forbidden" in raw):
        raise RulesError(f"{what}: give either allowed or forbidden")
    kinds = _texts(raw.get("kinds", list(KINDS)), f"{what}: kinds")
    if not kinds or set(kinds) - set(KINDS):
        raise RulesError(f"{what}: kinds can be {' and '.join(KINDS)}")
    if raw.get("level", "fix") not in ("fix", "review"):
        raise RulesError(f"{what}: level must be fix or review")
    return Rule(
        feature,
        kinds,
        raw.get("level", "fix"),
        str(raw.get("advice", "")),
        _texts(raw["allowed"], f"{what}: allowed") if "allowed" in raw else None,
        _texts(raw.get("forbidden", []), f"{what}: forbidden"),
        str(raw.get("path", "*")),
    )


def parse_rules(text: str) -> Rules:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise RulesError(str(error)) from error
    _known(data, {"settings", "rule", "place", "exempt"}, "rules file")
    settings = data.get("settings", {})
    _known(settings, set(Settings.__annotations__), "settings")
    if not all(isinstance(v, (int, float)) and v > 0 for v in settings.values()):
        raise RulesError("settings must be numbers above 0")
    places, exemptions = [], []
    for raw in data.get("place", []):
        _known(raw, {"name", "folder"}, "place")
        if not raw.get("name") or not raw.get("folder"):
            raise RulesError("every [[place]] needs a name and a folder")
        places.append(Place(raw["name"], raw["folder"].strip("/")))
    for raw in data.get("exempt", []):
        _known(raw, {"path", "features"}, "exempt")
        if not raw.get("path"):
            raise RulesError("every [[exempt]] needs a path")
        names = _texts(raw.get("features", []), "exempt: features")
        exemptions.append(Exemption(raw["path"], tuple(_feature(n) for n in names)))
    return Rules([_rule(r) for r in data.get("rule", [])], places, exemptions, Settings(**settings))


def load_rules(path: Path) -> Rules:
    """The person's rules, or no rules at all when they have not written any."""
    if not path.exists():
        return Rules()
    try:
        return parse_rules(path.read_text("utf-8"))
    except RulesError as error:
        raise RulesError(f"{path}: {error}") from error


def to_toml(rules: Rules) -> str:
    def quote(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)  # valid TOML for texts and lists of them

    lines: list[str] = []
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
    return "\n".join(lines)
