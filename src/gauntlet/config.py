"""Per-repo `gauntlet.toml` (optional). Strict: unknown keys and wrong types are errors, never silently ignored."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gauntlet.errors import GauntletError

KEYS = {
    "": {"language", "src", "crap", "mutation", "layers"},
    "crap": {"max"},
    "mutation": {"min_score"},
    "layers": {"order", "roots", "forbid"},
}
NOT_SOURCE = {"tests", "test", "docs", "doc", "examples", "benchmarks", "scripts", "build", "dist"}
RULE = re.compile(r"^(\S+) -> (\S+)(?: except (\S+(?:, \S+)*))?$")  # "A -> B" or "A -> B except C, D"


@dataclass(frozen=True)
class Rule:
    """Modules under `source` may not import anything under `target`, except what is under one of `allow`."""

    source: str
    target: str
    allow: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    crap_max: int = 8  # raised from the human-oriented 4-5: agents handle more complexity
    mutation_min: int = 90
    layers: tuple[str, ...] = ()  # outermost first; dependencies only point inward
    src: str = "."  # the code to mutate; module names start here
    roots: tuple[str, ...] = ()  # several such roots (e.g. one per package); empty means just `src`
    forbid: tuple[Rule, ...] = ()  # imports banned even where the layers would allow them
    explicit: frozenset[str] = frozenset()  # sections the repo set itself ("crap", "mutation"); the rest are defaults


def _section(path: Path, data: dict[str, Any], name: str) -> dict[str, Any]:
    table: dict[str, Any] = data.get(name, {}) if name else data
    unknown = sorted(set(table) - KEYS[name])
    if unknown:
        where = f"[{name}]" if name else "the top level"
        raise GauntletError(f"{path}: unknown key(s) {', '.join(unknown)} in {where}")
    return table


def integer(path: Path, table: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise GauntletError(f"{path}: {key} must be an integer between {lo} and {hi}")
    return value


def boolean(path: Path, table: dict[str, Any], key: str, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise GauntletError(f"{path}: {key} must be true or false")
    return value


def choice(path: Path, table: dict[str, Any], key: str, allowed: tuple[str, ...]) -> str:
    value = table.get(key, allowed[0])
    if value not in allowed:
        raise GauntletError(f"{path}: {key} must be one of {', '.join(allowed)}")
    return value


def _text(path: Path, table: dict[str, Any], key: str, default: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str):
        raise GauntletError(f"{path}: {key} must be a string")
    return value


def strings(path: Path, table: dict[str, Any], key: str, default: tuple[str, ...], label: str = "") -> tuple[str, ...]:
    value: Any = table.get(key, list(default))
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        raise GauntletError(f"{path}: {label or key} must be a list of non-empty strings")
    return tuple(str(x) for x in value)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def _rules(path: Path, table: dict[str, Any]) -> tuple[Rule, ...]:
    rules: list[Rule] = []
    for text in strings(path, table, "forbid", (), "layers.forbid"):
        m = RULE.match(text)
        if m is None:
            raise GauntletError(f"{path}: forbid rule {text!r} must look like 'A -> B' or 'A -> B except C, D'")
        rules.append(Rule(m[1], m[2], tuple(m[3].split(", ")) if m[3] else ()))
    return tuple(rules)


def source_dir(root: Path) -> str:
    """`src` for a src layout; the one top-level package of a flat layout; else the project root."""
    if (root / "src").is_dir():
        return "src"
    packages = [p.name for p in sorted(root.iterdir()) if (p / "__init__.py").is_file() and p.name not in NOT_SOURCE]
    return packages[0] if len(packages) == 1 else "."


def load(path: Path) -> Config:
    """The repo's config. It is optional: without one, everything is a default."""
    if not path.parent.is_dir():
        raise GauntletError(f"{path.parent} is not a directory")
    data = tomllib.loads(path.read_text()) if path.exists() else {}
    top = _section(path, data, "")
    sections = {name: _section(path, data, name) for name in KEYS if name}
    if top.get("language", "python") != "python":
        raise GauntletError(f"{path}: language must be 'python', the only one gauntlet supports")
    return Config(
        crap_max=integer(path, sections["crap"], "max", Config.crap_max, 1, 1000),
        mutation_min=integer(path, sections["mutation"], "min_score", Config.mutation_min, 0, 100),
        layers=strings(path, sections["layers"], "order", (), "layers.order"),
        src=_text(path, top, "src", source_dir(path.parent)),
        roots=strings(path, sections["layers"], "roots", (), "layers.roots"),
        forbid=_rules(path, sections["layers"]),
        explicit=frozenset(n for n, key in (("crap", "max"), ("mutation", "min_score")) if key in sections[n]),
    )
