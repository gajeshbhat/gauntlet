"""CRAP check: a score per function from its complexity (read by lizard) and the coverage of its own lines.

Coverage has one shape here, {file: {line: hit count}}: only executable lines appear in a file's map.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import lizard  # pyright: ignore[reportMissingTypeStubs]

from gauntlet.errors import GauntletError
from gauntlet.provenance import is_test, source_files
from gauntlet.safefs import MAX_SOURCE_BYTES, SKIP_DIRS, inside, read_text
from gauntlet.scope import Scope

Lines = dict[str, dict[int, int]]


def read_coverage(text: str) -> Lines:
    """coverage.py's JSON report."""
    try:
        files: dict[str, dict[str, list[int]]] = json.loads(text)["files"]
        return {
            name: {**{n: 0 for n in data["missing_lines"]}, **{n: 1 for n in data["executed_lines"]}}
            for name, data in files.items()
        }
    except (KeyError, TypeError, AttributeError, ValueError):  # json.JSONDecodeError is a ValueError
        raise GauntletError("cannot read coverage.json") from None


def crap_score(complexity: int, coverage: float) -> float:
    """complexity^2 * (1 - coverage)^3 + complexity: risky code is complex and untested."""
    if not 0.0 <= coverage <= 1.0:
        raise GauntletError(f"coverage must be within 0..1, got {coverage}")
    return complexity**2 * (1 - coverage) ** 3 + complexity


@dataclass(frozen=True)
class Finding:
    name: str
    line: int
    complexity: int
    coverage: float
    crap: float


@dataclass(frozen=True)
class CleanResult:
    evaluated: int  # functions looked at; 0 means the gate saw nothing and must not pass
    offenders: list[tuple[str, Finding]]


def _functions(filename: str, source: str) -> list[Any]:
    return cast(
        "list[Any]",
        lizard.analyze_file.analyze_source_code(filename, source).function_list,  # pyright: ignore[reportUnknownMemberType]
    )


def _finding(fn: Any, hits: dict[int, int] | None) -> Finding:  # noqa: ANN401
    executable = [n for n in range(fn.start_line, fn.end_line + 1) if hits is None or n in hits]
    covered = 0 if hits is None else sum(hits[n] > 0 for n in executable)
    complexity = int(fn.cyclomatic_complexity)
    coverage = covered / len(executable) if executable else float(complexity == 1)  # branches but no lines: hidden
    return Finding(str(fn.name), int(fn.start_line), complexity, coverage, crap_score(complexity, coverage))


def function_findings(filename: str, source: str, hits: dict[int, int] | None) -> list[Finding]:
    """One finding per function in `source`; `hits` maps the executable lines of the file to their hit counts.

    `hits` of None means the coverage report never mentions the file: nothing exercised it, so it counts as 0%."""
    return [_finding(fn, hits) for fn in _functions(filename, source)]


def _measure(root: Path, rel: str, hits: dict[int, int] | None, scope: Scope, max_bytes: int) -> list[Finding]:
    functions = _functions(rel, read_text(inside(root, rel), max_bytes))
    return [_finding(fn, hits) for fn in functions if scope.overlaps(rel, fn.start_line, fn.end_line)]


def _clean_key(key: str) -> tuple[str, bool]:
    """The report path made relative, and whether it was absolute (rooted at the directory the tests ran in)."""
    foreign_root = key.startswith("/")
    key = key.lstrip("/")
    if ".." in key.split("/"):
        raise GauntletError(f"{key!r} escapes the project root")
    return key, foreign_root


def _longest_under_prefix(key: str, files: list[str]) -> str | None:
    """The project file that ends `key` when the report put extra leading directories before it."""
    if any(part in SKIP_DIRS for part in key.split("/")):  # never credit a dependency's coverage to our file
        return None
    return max((f for f in files if key.endswith("/" + f)), key=len, default=None)


def locate(key: str, files: list[str]) -> str | None:
    """The source file a coverage path names. Reports are relative to different roots, so match by path suffix."""
    key, foreign_root = _clean_key(key)
    if key in files:
        return key
    shorter = [f for f in files if f.endswith("/" + key)]
    if len(shorter) > 1:
        raise GauntletError(f"coverage path {key!r} matches more than one file: {', '.join(sorted(shorter))}")
    if shorter:
        return shorter[0]
    return _longest_under_prefix(key, files) if foreign_root else None


def _measured(lines: Lines, files: list[str]) -> Lines:
    """The coverage report keyed by project-relative source path; a report that names none of them is wrong."""
    found = {rel: hits for key, hits in lines.items() if (rel := locate(key, files)) is not None}
    if not found:
        raise GauntletError("the coverage report mentions no source file of this project: wrong report or empty tests")
    return found


def check(
    root: Path,
    lines: Lines,
    crap_max: float,
    scope: Scope,
    max_bytes: int = MAX_SOURCE_BYTES,
) -> CleanResult:
    files = source_files(root)
    measured = _measured(lines, files)
    evaluated = 0
    offenders: list[tuple[str, Finding]] = []
    for rel in (f for f in files if not is_test(f)):
        found = _measure(root, rel, measured.get(rel), scope, max_bytes)
        evaluated += len(found)
        offenders += [(rel, f) for f in found if f.crap > crap_max]
    return CleanResult(evaluated, offenders)
