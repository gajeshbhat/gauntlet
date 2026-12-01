"""Mutation check: the share of planted bugs (mutants) the tests caught, among the mutants in scope.

The report is one `<mutant>: <status>` line per mutant, as `mutmut results --all true` prints it, optionally followed
by a tab and the change the mutant made. mutmut itself never runs here: see steps.py.
"""

import ast
from pathlib import Path

from gauntlet.errors import GauntletError
from gauntlet.results import Mutation
from gauntlet.safefs import MAX_SOURCE_BYTES, inside, read_text
from gauntlet.scope import Scope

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
ROOTS = ("", "src/", "source/")  # mutmut names a module by its path from the project root, less one of these
DEF = (ast.FunctionDef, ast.AsyncFunctionDef)


def _defs(rel: str, prefix: str, body: list[ast.stmt]) -> dict[str, Where]:
    """The functions defined directly in `body`, under mutmut's name for them."""
    return {
        f"{prefix}{node.name}": (rel, node.lineno, node.end_lineno or node.lineno)
        for node in body
        if isinstance(node, DEF)
    }


def _functions(rel: str, text: str) -> dict[str, Where]:
    """mutmut's name for every function and method of the module (`x_f`, `xǁClassǁmethod`) -> where it is."""
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError):
        return {}
    found = _defs(rel, "x_", body)
    for node in body:
        if isinstance(node, ast.ClassDef):
            found |= _defs(rel, f"xǁ{node.name}ǁ", node.body)
    return found


def _module(root: Path, module: str) -> dict[str, Where]:
    stem = module.replace(".", "/")
    for rel in (f"{base}{stem}{tail}" for base in ROOTS for tail in (".py", "/__init__.py")):
        path = inside(root, rel)
        if path.is_file():
            return _functions(rel, read_text(path, MAX_SOURCE_BYTES))
    return {}


def locate(names: list[str], root: Path) -> dict[str, Where]:
    """`pkg.mod.x_f__mutmut_3` is in function `f` of pkg/mod.py; a name that points at no function is left out."""
    modules: dict[str, dict[str, Where]] = {}
    found: dict[str, Where] = {}
    for name in names:
        module, _, function = name.rpartition("__mutmut_")[0].rpartition(".")
        if not module:
            continue
        if module not in modules:
            modules[module] = _module(root, module)
        if function in modules[module]:
            found[name] = modules[module][function]
    return found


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


def _in_scope(where: Where | None, caught: bool, scope: Scope) -> bool:
    """A mutant nobody can place is judged only when it survived: it can lower a scoped score, never raise it."""
    if where is None:
        return not (scope.entries and caught)
    return scope.overlaps(*where)


def _finding(row: Row, where: Where | None) -> str:
    name, status, change = row
    place = f"{where[0]}:{where[1]}: " if where else ""
    return f"{place}{name}: {status}" + (f" [{change}]" if change else "")


def check(text: str, root: Path, scope: Scope) -> Mutation:
    rows = _rows(text)
    places = locate([name for name, _, _ in rows], root)
    seen = [r for r in rows if _in_scope(places.get(r[0]), r[1] in CAUGHT, scope)]
    if not seen:
        raise GauntletError("no mutants in scope: --only matched no code the mutation tool changed")
    survivors = [_finding(r, places.get(r[0])) for r in seen if r[1] not in CAUGHT]
    caught = len(seen) - len(survivors)
    return Mutation(100 * caught / len(seen), survivors, caught, len(seen))
