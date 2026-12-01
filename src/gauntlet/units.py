"""The functions of a Python source and their cyclomatic complexity, from Python's own parser.

No comment can hide a function from it. A lambda belongs to the function around it; one outside any function is a
unit of its own.
"""

import ast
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


def parse(text: str) -> ast.Module:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise GauntletError(type(e).__name__) from None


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


def _units(node: ast.AST, nested: bool) -> Iterator[Unit]:
    for child in ast.iter_child_nodes(node):
        function = isinstance(child, FUNCTION)
        if isinstance(child, FUNCTION) or (isinstance(child, ast.Lambda) and not nested):
            name = child.name if isinstance(child, FUNCTION) else "<lambda>"
            yield Unit(name, child.lineno, child.end_lineno or child.lineno, 1 + sum(map(_branches, _own(child))))
        yield from _units(child, nested or function or isinstance(child, ast.Lambda))


def units(text: str) -> list[Unit]:
    try:
        return list(_units(parse(text), nested=False))
    except RecursionError:
        raise GauntletError("RecursionError") from None
