from pathlib import Path

import pytest
from helpers import tree

from gauntlet.exclusions import pragmas
from gauntlet.scope import Scope, parse


@pytest.mark.parametrize(
    "comment",
    [
        "# pragma: no mutate",
        "# pragma: no mutate: why",
        "# note # pragma: no cover, no mutate",
        "# pragma: please no mutate",
    ],
)
def test_every_comment_mutmut_honours_counts(tmp_path: Path, comment: str) -> None:
    tree(tmp_path, {"a.py": f"x = 1\ny = 2  {comment}\n"})
    assert pragmas(tmp_path, Scope()) == ([f"a.py:2: y = 2  {comment}"], [])


@pytest.mark.parametrize(
    "line",
    [
        "x = 1  # pragma: no cover",
        "x = 1  # nosec",
        "x = '# pragma: no mutate'",
        "x = 1  #pragma: no mutate",
        "# no mutate",
    ],
)
def test_what_mutmut_ignores_does_not_count(tmp_path: Path, line: str) -> None:
    tree(tmp_path, {"a.py": f"{line}\n"})
    assert pragmas(tmp_path, Scope()) == ([], [])


@pytest.mark.parametrize(
    "tail",
    ["block", "start", "end", ": block", "block, because", ":  start of it", "block, a, b", "block (no mutate x)"],
)
def test_a_pragma_that_hides_more_than_its_line_is_a_region(tmp_path: Path, tail: str) -> None:
    tree(tmp_path, {"a.py": f"# pragma: no mutate {tail}\n"})
    assert pragmas(tmp_path, Scope()) == ([], [f"a.py:1: # pragma: no mutate {tail}"])


def test_a_line_pragma_may_mention_a_block(tmp_path: Path) -> None:
    tree(tmp_path, {"a.py": "x = 1  # pragma: no mutate (not a block)\n"})
    assert len(pragmas(tmp_path, Scope())[0]) == 1


def test_a_pragma_counts_anywhere_in_a_file_the_scope_touches(tmp_path: Path) -> None:
    """It can hide other lines: the rest of its statement, or everything below it."""
    source = "x = 1  # pragma: no mutate\n# pragma: no mutate block\n\ny = 2\n"
    tree(tmp_path, {"a.py": source})
    assert pragmas(tmp_path, parse(["a.py:4-4"])) == (
        ["a.py:1: x = 1  # pragma: no mutate"],
        ["a.py:2: # pragma: no mutate block"],
    )
    assert pragmas(tmp_path, parse(["b.py"])) == ([], [])


def test_only_python_sources_outside_the_tests_and_never_ignored_files(tmp_path: Path) -> None:
    line = "x = 1  # pragma: no mutate\n"
    skipped = {
        ".gitignore": ".venv/\n",
        ".venv/x.py": line,
        "notes.txt": line,
        "tests/test_a.py": line,
        "conftest.py": line,
    }
    tree(tmp_path, {**skipped, "src/tests/real.py": line, "vendor/venv/y.py": line})
    single, _ = pragmas(tmp_path, Scope())
    assert [s.partition(":")[0] for s in single] == ["src/tests/real.py", "vendor/venv/y.py"]


def test_a_form_feed_does_not_shift_the_lines(tmp_path: Path) -> None:
    tree(tmp_path, {"a.py": "x = 1\n\f\ny = 2  # pragma: no mutate\n"})
    assert pragmas(tmp_path, Scope())[0] == ["a.py:3: y = 2  # pragma: no mutate"]


def test_symlinks_out_of_the_root_are_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    tree(root, {})
    (tmp_path / "outside.py").write_text("x = 1\n")
    (root / "link.py").symlink_to(tmp_path / "outside.py")
    with pytest.raises(ValueError, match="escapes the project root"):
        pragmas(root, Scope())


def test_sources_python_cannot_read_are_errors(tmp_path: Path) -> None:
    tree(tmp_path, {"bad.py": "x = (\n"})
    with pytest.raises(ValueError, match=r"^cannot analyse bad\.py: TokenError$"):
        pragmas(tmp_path, Scope())


@pytest.mark.parametrize("tail", ["", ":", "because, block", "x (no mutate block)"])
def test_a_line_pragma_is_not_a_region_whatever_follows(tmp_path: Path, tail: str) -> None:
    tree(tmp_path, {"a.py": f"x = 1  # pragma: no mutate{tail}\n"})
    assert len(pragmas(tmp_path, Scope())[0]) == 1
