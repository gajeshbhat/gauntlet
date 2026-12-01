"""Exclusion comments: the gates must not be dodgeable by hiding code from them."""

import io
import re
import tokenize
from pathlib import Path

from gauntlet.errors import GauntletError
from gauntlet.provenance import source_files
from gauntlet.safefs import MAX_SOURCE_BYTES, inside, read_text
from gauntlet.scope import Scope

# coverage.py's default exclude regex (case-insensitive, optional colon) plus `no branch`, mutmut and bandit
PRAGMA = re.compile(
    r"#\s*(?i:pragma)[:\s]?\s*(?i:no)\s*(?i:cover|branch)|#\s*pragma:\s*no\s+mutate\b|#\s*nosec\b",
)


def comments(text: str) -> list[tuple[int, str]]:
    """Real comments only: pragma text inside string literals does not count."""
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        return [(t.start[0], t.string) for t in tokens if t.type == tokenize.COMMENT]
    except (tokenize.TokenError, SyntaxError) as e:
        raise GauntletError(type(e).__name__) from None


def pragmas(root: Path, scope: Scope) -> list[str]:
    out: list[str] = []
    for rel in source_files(root):
        text = read_text(inside(root, rel), MAX_SOURCE_BYTES)
        try:
            found = comments(text)
        except GauntletError as e:
            raise GauntletError(f"cannot analyse {rel}: {e}") from None
        lines = text.splitlines()
        out += [
            f"{rel}:{n}: {lines[n - 1].strip()}"
            for n, comment in found
            if PRAGMA.search(comment) and scope.contains(rel, n)
        ]
    return out
