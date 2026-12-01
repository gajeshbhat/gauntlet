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


def pragmas(root: Path, scope: Scope) -> tuple[list[str], list[str]]:
    """(single-line pragmas in scope, pragmas that hide a whole region), each as `file:line: code`.

    A region counts wherever it is in a file the scope touches: it can hide lines far below the comment."""
    single: list[str] = []
    regions: list[str] = []
    for rel in (f for f in source_files(root) if not is_test(f)):
        text = read_text(inside(root, rel), MAX_SOURCE_BYTES)
        try:
            found = comments(text)
        except GauntletError as e:
            raise GauntletError(f"cannot analyse {rel}: {e}") from None
        lines = text.split("\n")
        for n, comment in found:
            shown = f"{rel}:{n}: {lines[n - 1].strip()}"
            if not _is_pragma(comment):
                continue
            if _is_region(comment):
                regions += [shown] if scope.touches(rel) else []
            elif scope.contains(rel, n):
                single.append(shown)
    return single, regions
