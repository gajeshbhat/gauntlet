"""The functions of a Python source and their cyclomatic complexity, from Python's own parser.

No comment can hide a function from it. A lambda belongs to the function around it; one outside any function is a
unit of its own.
"""

import ast
import sys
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


NEVER_MUTATED = {"__getattribute__", "__setattr__", "__new__"}


def is_mutable(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """mutmut leaves some methods alone, and any decorated function, except a lone @staticmethod or @classmethod."""
    names = [d.id if isinstance(d, ast.Name) else "" for d in fn.decorator_list]
    return fn.name not in NEVER_MUTATED and (not names or names in (["staticmethod"], ["classmethod"]))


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


def _unit(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> Unit:
    complexity = 1 + sum(map(_branches, _own(node)))
    end = node.end_lineno or node.lineno
    if isinstance(node, ast.Lambda):
        return Unit("<lambda>", node.lineno, end, complexity)
    return Unit(node.name, node.lineno, end, complexity, is_mutable(node))


def _units(node: ast.AST, nested: bool) -> Iterator[Unit]:
    for child in ast.iter_child_nodes(node):
        function = isinstance(child, (*FUNCTION, ast.Lambda))
        if isinstance(child, FUNCTION) or (isinstance(child, ast.Lambda) and not nested):
            yield _unit(child)
        yield from _units(child, nested or function)


def units(text: str) -> list[Unit]:
    try:
        return list(_units(parse(text), nested=False))
    except RecursionError:
        raise GauntletError("RecursionError") from None
