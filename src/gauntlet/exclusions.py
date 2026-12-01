"""`# pragma: no mutate` comments: what they mark gets no mutants, so each one needs the human's leave."""

import io
import tokenize
from pathlib import Path

from gauntlet.errors import GauntletError
from gauntlet.provenance import is_test, source_files
from gauntlet.safefs import MAX_SOURCE_BYTES, inside, read_text
from gauntlet.scope import Scope

REGIONS = {"block", "start", "end"}  # these hide more than their own line


def comments(text: str) -> list[tuple[int, str]]:
    """Real comments only: pragma text inside string literals does not count."""
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        return [(t.start[0], t.string) for t in tokens if t.type == tokenize.COMMENT]
    except (tokenize.TokenError, SyntaxError) as e:
        raise GauntletError(type(e).__name__) from None


def _is_pragma(comment: str) -> bool:
    """The test mutmut makes: both texts, whatever is around them."""
    return "# pragma:" in comment and "no mutate" in comment


def _is_region(comment: str) -> bool:
    rest = comment.partition("no mutate")[2].strip().lstrip(": ").split(",", 1)[0].split()
    return rest[:1] != [] and rest[0] in REGIONS


def _pragmas_in(root: Path, rel: str) -> list[tuple[str, str]]:
    """(where and what, the comment) for each pragma of a file."""
    text = read_text(inside(root, rel), MAX_SOURCE_BYTES)
    lines = text.split("\n")
    try:
        return [(f"{rel}:{n}: {lines[n - 1].strip()}", c) for n, c in comments(text) if _is_pragma(c)]
    except GauntletError as e:
        raise GauntletError(f"cannot analyse {rel}: {e}") from None


def pragmas(root: Path, scope: Scope) -> tuple[list[str], list[str]]:
    """(single-line pragmas, pragmas that hide a whole region) in the files the scope touches, as `file:line: code`.

    Wherever they are in the file: either kind can hide lines other than its own."""
    files = [f for f in source_files(root) if scope.touches(f) and not is_test(f)]
    found = [pragma for rel in files for pragma in _pragmas_in(root, rel)]
    single = [shown for shown, comment in found if not _is_region(comment)]
    return single, [shown for shown, comment in found if _is_region(comment)]
