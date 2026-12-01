"""Mutation check: the share of planted bugs (mutants) the tests caught, among the mutants in scope.

The report is one `<mutant>: <status>` line per mutant, as `mutmut results --all true` prints it, optionally followed
by a tab and the change the mutant made. mutmut itself never runs here: see steps.py.
"""

import ast
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path

from gauntlet.errors import GauntletError
from gauntlet.provenance import looks_like_test
from gauntlet.results import Mutation
from gauntlet.safefs import MAX_SOURCE_BYTES, inside, read_text
from gauntlet.scope import Scope
from gauntlet.units import FUNCTION, Unit, is_mutable, parse, units

Where = tuple[str, int, int]  # where a mutant's code is: project-relative file, first line, last line
Row = tuple[str, str, str]  # mutant, status, the change it made ("" when the report does not say)
CAUGHT = {"killed", "timeout", "segfault"}
IGNORED = {"skipped"}
NEVER_RAN = "not checked"
EMPTY = "no mutants found: mutmut found nothing to change in the source"
BROKEN = (
    "mutmut checked no mutant: its tests never ran (a failing test or a layout it cannot handle makes it "
    "stop before the first mutant)"
)


def _module(rel: str) -> str:
    """mutmut's name for a file's module."""
    return rel.removesuffix(".py").replace("/", ".").removeprefix("src.")


def _name(module: str, function: str) -> str:
    return f"{module}.{function}".replace(".__init__.", ".")


def _mutable_in(prefix: str, parent: ast.Module | ast.ClassDef) -> list[tuple[str, int, int]]:
    """(mutmut's name in its module, first and last line) of the functions directly in `parent` that it can mutate."""
    return [
        (f"{prefix}{node.name}", node.lineno, node.end_lineno or node.lineno)
        for node in parent.body
        if isinstance(node, FUNCTION) and is_mutable(node, parent)
    ]


def _functions(rel: str, text: str) -> dict[str, Where]:
    """mutmut's name for each function and method it can mutate (`m.x_f`, `m.xǁClassǁmethod`) -> where it is.

    Two that share a name are left out: nobody can tell whose a mutant of that name is."""
    module, tree = _module(rel), parse(text)
    found = _mutable_in("x_", tree)
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            found += _mutable_in(f"xǁ{node.name}ǁ", node)
    count = Counter(name for name, _, _ in found)
    return {_name(module, name): (rel, lo, hi) for name, lo, hi in found if count[name] == 1}


def _read(root: Path, rel: str) -> str:
    return read_text(inside(root, rel), MAX_SOURCE_BYTES)


def places(root: Path, files: Iterable[str]) -> dict[str, Where]:
    """Where each function that can have mutants is, by mutmut's name for it. `files` are the ones it mutated."""
    found: dict[str, Where] = {}
    modules: dict[str, str] = {}
    for rel in files:
        module = _name(_module(rel), "")
        if module in modules:
            raise GauntletError(f"mutmut cannot tell {modules[module]} and {rel} apart: rename one")
        modules[module] = rel
        found |= _functions(rel, _read(root, rel))
    return found


def _place(mutant: str, where: Mapping[str, Where]) -> Where | None:
    return where.get(mutant.rpartition("__mutmut_")[0])


def _rows(text: str) -> list[Row]:
    rows: list[Row] = []
    for line in text.splitlines():
        head, _, change = line.partition("\t")
        name, _, status = head.strip().partition(": ")
        if status and status not in IGNORED:
            rows.append((name, status, change.strip()))
    if not rows:
        raise GauntletError(EMPTY)
    if all(status == NEVER_RAN for _, status, _ in rows):
        raise GauntletError(BROKEN)
    return rows


def _counts(where: Where | None, caught: bool, scope: Scope) -> bool:
    """Whether a mutant is judged. Some are only judged when they survived: they can lower a score, never raise it.

    Those are, under a scope, the ones nobody can place, and always the ones in a test next to the code: a changed test
    fails by itself, which says nothing about the code. It still counts for what it hides."""
    if where is None:
        return not (scope.entries and caught)
    return scope.overlaps(*where) and not (caught and looks_like_test(where[0]))


def _finding(row: Row, where: Where | None) -> str:
    name, status, change = row
    place = f"{where[0]}:{where[1]}: " if where else ""
    return f"{place}{name}: {status}" + (f" [{change}]" if change else "")


def check(text: str, where: Mapping[str, Where], scope: Scope) -> Mutation:
    seen = [r for r in _rows(text) if _counts(_place(r[0], where), r[1] in CAUGHT, scope)]
    if not seen:
        raise GauntletError("no mutants in scope: it touches no code mutmut changed")
    survivors = [_finding(r, _place(r[0], where)) for r in seen if r[1] not in CAUGHT]
    caught = len(seen) - len(survivors)
    return Mutation(100 * caught / len(seen), survivors, caught, len(seen))


def _proven(unit: Unit, every: list[Unit], mutated: set[tuple[int, int]]) -> bool:
    """Whether the function that mutmut sees `unit` as part of has mutants, with nothing it skips in between."""
    around = [u for u in every if u.line <= unit.line and unit.end <= u.end]  # includes the unit itself
    return all(u.mutable for u in around) and any((u.line, u.end) in mutated for u in around)


def _unproven(rel: str, text: str, mutated: set[tuple[int, int]], scope: Scope) -> list[str]:
    every = units(text)
    return [
        f"{rel}:{u.line}: {u.name} has {u.complexity - 1} branch{'es' if u.complexity > 2 else ''} and no mutants"
        for u in every
        if u.complexity > 1 and scope.overlaps(rel, u.line, u.end) and not _proven(u, every, mutated)
    ]


def unmutated(text: str, where: Mapping[str, Where], root: Path, files: Iterable[str], scope: Scope) -> list[str]:
    """The functions in scope that branch, in `files`, and that no mutant is in: the score says nothing about them."""
    hit = {_place(name, where) for name, _, _ in _rows(text)} - {None}
    spans = {rel: {(w[1], w[2]) for w in hit if w and w[0] == rel} for rel in files}
    return [line for rel, mutated in spans.items() for line in _unproven(rel, _read(root, rel), mutated, scope)]
