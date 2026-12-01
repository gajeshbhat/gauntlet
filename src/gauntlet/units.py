"""The functions of a Python source and their cyclomatic complexity, from Python's own parser.

No comment can hide a function from it. A lambda belongs to the function around it; one outside any function is a
unit of its own.
"""

import ast
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from gauntlet.errors import GauntletError

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
BRANCH = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.comprehension, ast.match_case)


@dataclass(frozen=True)
class Unit:
    name: str
    line: int
    end: int
    complexity: int
    mutable: bool = True  # False: mutmut never mutates it, nor anything in it (see `is_mutable`)


def parse(text: str) -> ast.Module:
    try:
        return ast.parse(text)
    except SyntaxError as e:
        python = f"{sys.version_info.major}.{sys.version_info.minor}"
        raise GauntletError(
            f"SyntaxError on line {e.lineno or '?'} (gauntlet itself runs on Python {python})"
        ) from None
    except (ValueError, RecursionError, MemoryError) as e:
        raise GauntletError(type(e).__name__) from None


ENUMS = {"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"}
ENUM_HOOKS = {"__init__", "_generate_next_value_"}
NEVER_MUTATED = {"__getattribute__", "__setattr__", "__new__"}


def _is_enum(parent: ast.AST) -> bool:
    """Whether mutmut takes `parent` for an enum: it goes by the name of a base, whatever that is."""
    bases = parent.bases if isinstance(parent, ast.ClassDef) else []
    values = [base.value if isinstance(base, ast.Starred) else base for base in bases]
    return any((v.attr if isinstance(v, ast.Attribute) else getattr(v, "id", "")) in ENUMS for v in values)


def _spelled(node: ast.expr) -> str:
    """The name as it is written. Python takes `ｓtaticmethod` for `staticmethod`, and mutmut does not; its letters
    are wider (columns count UTF-8 bytes)."""
    if isinstance(node, ast.Name) and (node.end_col_offset or 0) - node.col_offset == len(node.id):
        return node.id
    return ""


def is_mutable(fn: ast.FunctionDef | ast.AsyncFunctionDef, parent: ast.AST) -> bool:
    """mutmut leaves some methods alone, and any decorated function, except a lone @staticmethod or @classmethod."""
    if fn.name in NEVER_MUTATED or (fn.name in ENUM_HOOKS and _is_enum(parent)):
        return False
    return not fn.decorator_list or [_spelled(d) for d in fn.decorator_list] in (["staticmethod"], ["classmethod"])


def _own(node: ast.AST) -> Iterator[ast.AST]:
    """Everything under `node` except the functions nested in it: those are units of their own."""
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, FUNCTION):
            yield child
            yield from _own(child)


def _branches(node: ast.AST) -> int:
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    return int(isinstance(node, BRANCH))


def _unit(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, parent: ast.AST) -> Unit:
    complexity = 1 + sum(map(_branches, _own(node)))
    end = node.end_lineno or node.lineno
    if isinstance(node, ast.Lambda):
        return Unit("<lambda>", node.lineno, end, complexity)
    return Unit(node.name, node.lineno, end, complexity, is_mutable(node, parent))


def _units(node: ast.AST, nested: bool) -> Iterator[Unit]:
    for child in ast.iter_child_nodes(node):
        function = isinstance(child, (*FUNCTION, ast.Lambda))
        if isinstance(child, FUNCTION) or (isinstance(child, ast.Lambda) and not nested):
            yield _unit(child, node)
        yield from _units(child, nested or function)


def units(text: str) -> list[Unit]:
    try:
        return list(_units(parse(text), nested=False))
    except RecursionError:
        raise GauntletError("RecursionError") from None


Key = tuple[str, tuple[str, ...], int]  # what it is, the names around it and its own, its number among equals


def _definitions(node: ast.AST, path: tuple[str, ...]) -> Iterator[tuple[str, tuple[str, ...], ast.AST, int, int]]:
    for child in ast.iter_child_nodes(node):
        here = (*path, child.name) if isinstance(child, (*FUNCTION, ast.ClassDef)) else path
        if isinstance(child, (*FUNCTION, ast.Lambda)):
            yield type(child).__name__, here, child, child.lineno, child.end_lineno or child.lineno
        yield from _definitions(child, here)


def definitions(text: str) -> dict[Key, tuple[str, int, int]]:
    """Every function and lambda -> its code (without positions or comments), first and last line."""
    found: dict[Key, tuple[str, int, int]] = {}
    seen: Counter[tuple[str, tuple[str, ...]]] = Counter()
    try:
        for kind, path, node, lo, hi in _definitions(parse(text), ()):
            seen[kind, path] += 1
            found[kind, path, seen[kind, path]] = (ast.dump(node), lo, hi)
    except RecursionError:
        raise GauntletError("RecursionError") from None
    return found
