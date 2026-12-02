import contextlib
import subprocess
from pathlib import Path

import pytest
from helpers import git

from gauntlet.changed import entries, spans
from gauntlet.provenance import git_output
from gauntlet.scope import Scope

OLD = "a\nb\nc\nd\ne\n"


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (OLD, []),
        ("a\nb\r\nc\nd\ne", []),  # line endings are not a change
        ("a\nB\nc\nd\ne\n", [(2, 2)]),
        ("a\nB\nC\nd\ne\n", [(2, 3)]),
        ("a\nb\nx\ny\nc\nd\ne\n", [(3, 4)]),
        ("x\na\nb\nc\nd\ne\nz\n", [(1, 1), (7, 7)]),
        ("a\nb\nd\ne\n", [(3, 3)]),  # c is gone: the line that took its place
        ("a\nb\nc\nd\n", [(4, 4)]),  # the last line is gone: the new last line
        ("b\nc\nd\ne\n", [(1, 1)]),
        ("", [(1, 1)]),
    ],
)
def test_spans_are_the_lines_of_the_new_text_that_differ(new: str, expected: list[tuple[int, int]]) -> None:
    assert spans(OLD, new) == expected


def test_an_added_file_text_is_one_span() -> None:
    assert spans("", "a\nb\n") == [(1, 2)]


def test_a_removed_last_line_points_at_the_one_line_left() -> None:
    assert spans("a\nb\n", "a\n") == [(1, 1)]


def test_every_file_is_compared_with_its_own_old_content(repo: Path) -> None:
    (repo / "empty.py").write_text("")
    (repo / "c.py").write_text("1\n2\n3\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more", "--no-gpg-sign")
    (repo / "c.py").write_text("1\n2\n3\n4\n")
    (repo / "pkg" / "a.py").write_text("a\nb\nc\nd\nE\n")
    assert entries(repo, "HEAD") == [("/c.py", (4, 4)), ("/pkg/a.py", (5, 5))]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text(OLD)
    (tmp_path / "b.py").write_text("one\ntwo\n")
    (tmp_path / "has space.py").write_text("x\n")
    (tmp_path / "notes.txt").write_text("old\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init", "--no-gpg-sign")
    return tmp_path


def test_nothing_changed_means_no_entries(repo: Path) -> None:
    assert entries(repo, "HEAD") == []


def test_entries_are_the_changed_ranges_of_source_files_only(repo: Path) -> None:
    (repo / "pkg" / "a.py").write_text("a\nB\nc\nd\ne\nf\n")
    (repo / "has space.py").write_text("x\ny\n")
    (repo / "notes.txt").write_text("new\n")  # not source
    (repo / "new.py").write_text("fresh\n")  # untracked: all of it
    (repo / "b.py").unlink()  # deleted: nothing left to check
    assert entries(repo, "HEAD") == [
        ("/has space.py", (2, 2)),
        ("/new.py", None),
        ("/pkg/a.py", (2, 2)),
        ("/pkg/a.py", (6, 6)),
    ]


def test_the_comparison_is_against_the_named_commit_and_includes_committed_work(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "b.py").write_text("one\nTWO\n")
    git(repo, "commit", "-q", "-am", "work", "--no-gpg-sign")
    (repo / "b.py").write_text("one\nTWO\nthree\n")
    assert entries(repo, "HEAD") == [("/b.py", (3, 3))]
    assert entries(repo, "main") == [("/b.py", (2, 3))]
    assert entries(repo, "HEAD~1") == [("/b.py", (2, 3))]


def test_old_content_that_is_not_text_makes_the_whole_file_changed(repo: Path) -> None:
    (repo / "bin.py").write_bytes(b"\xff\xfe\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "bin", "--no-gpg-sign")
    (repo / "bin.py").write_text("text\n")
    assert entries(repo, "HEAD") == [("/bin.py", None)]


def test_a_file_whose_name_holds_a_newline_is_in_scope_as_a_whole(repo: Path) -> None:
    (repo / "odd\nname.py").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "odd", "--no-gpg-sign")
    (repo / "b.py").write_text("one\n2\n")
    assert entries(repo, "HEAD") == [("/b.py", (2, 2)), ("/odd\nname.py", None)]


@pytest.mark.parametrize("ref", ["-x", "--output=/tmp/x", "a b", "", "a;b", "$(x)", "a\nb"])
def test_a_ref_that_could_be_an_option_or_more_is_refused(repo: Path, ref: str) -> None:
    with pytest.raises(ValueError, match=r"^bad --changed value .*: expected a commit, branch or tag$"):
        entries(repo, ref)


@pytest.mark.parametrize("ref", ["HEAD", "main", "HEAD~0", "HEAD^{commit}", "main@{0}", "v1.0-rc_1/x"])
def test_ordinary_refs_are_allowed(repo: Path, ref: str) -> None:
    git(repo, "tag", "v1.0-rc_1/x")
    assert entries(repo, ref) == []


def test_a_ref_that_is_no_commit_is_a_clear_error(repo: Path) -> None:
    with pytest.raises(ValueError, match=rf"^--changed: 'nope' is not a commit in {repo}$"):
        entries(repo, "nope")
    git(repo, "tag", "a-file", "HEAD:b.py")
    with pytest.raises(ValueError, match="'a-file' is not a commit"):
        entries(repo, "a-file")


@pytest.mark.parametrize("char", ["\f", "\v", "\x1c", "\x85", "\u2028"])
def test_lines_are_counted_the_way_python_counts_them(char: str) -> None:
    """str.splitlines() also splits at these: the changed line would get a number further down, out of its function."""
    before = f"# {char * 5}\ndef f():\n    return 1\n"
    assert spans(before, before.replace("1", "2")) == [(3, 3)]


def test_git_never_fetches_a_missing_object_with_a_program_the_repo_names(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A partial clone fetches missing objects on demand, through whatever `uploadpack` its configuration names."""
    outside = tmp_path_factory.mktemp("outside")
    marker, script = outside / "ran", outside / "up.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n")
    script.chmod(0o755)
    blob = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD:pkg/a.py"], capture_output=True, text=True, check=True
    )
    name = blob.stdout.strip()
    (repo / ".git" / "objects" / name[:2] / name[2:]).unlink()
    for key, value in {
        "core.repositoryformatversion": "1", "extensions.partialClone": "origin", "remote.origin.promisor": "true",
        "remote.origin.url": str(repo), "remote.origin.uploadpack": str(script),
    }.items():  # fmt: skip
        git(repo, "config", key, value)
    with contextlib.suppress(ValueError):
        entries(repo, "HEAD")
    assert not marker.exists()


def test_a_project_below_the_top_of_the_repository_is_compared_with_itself(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    for rel, text in {"src/a.py": "new\n", "sub/src/a.py": "old\n", "sub/src/b.py": "same\n"}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "x", "--no-gpg-sign")
    (tmp_path / "sub" / "src" / "a.py").write_text("new\n")  # what the file of that name at the top holds
    assert entries(tmp_path / "sub", "HEAD") == [("/src/a.py", (1, 1))]


def test_tests_are_not_compared_so_their_encoding_does_not_matter(repo: Path) -> None:
    (repo / "tests").mkdir()
    (repo / "tests" / "test_old.py").write_bytes(b"# coding: latin-1\nx = '\xe9'\n")
    assert entries(repo, "HEAD") == []


def test_an_unchanged_byte_order_mark_is_no_change(repo: Path) -> None:
    (repo / "bom.py").write_bytes(b"\xef\xbb\xbfx = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "bom", "--no-gpg-sign")
    assert entries(repo, "HEAD") == []


QUOTED = 'OLD = """\n\n\ndef grade(x):\n    return x or 1\n\n\n# end\n"""\n'


@pytest.mark.parametrize(
    ("old", "new", "line"),
    [
        (QUOTED, QUOTED.replace('OLD = """', "OLD = 1").replace('# end\n"""\n', "# end\n"), 4),
        ("@by(1)\ndef f():\n    return 1\n", "@by(2)\ndef f():\n    return 1\n", 2),
        (
            "def f(x):\n    if x:\n        return 1\n    return 2\n\n\ndef g(): ...\n",
            "def f(x):\n    if x:\n        return 1\n\n\ndef g(): ...\n",
            1,
        ),
        ("def f():\n    return 1\n", "if x:\n    def f():\n        return 1\n\n\ndef f():\n    return 1\n", 2),
        ("x = 1\nf = lambda: 1\n", "x = 1\nf = (\n    lambda: 2)\n", 3),
        ("class A:\n    def f(self):\n        return 1\n", "class B:\n    def f(self):\n        return 1\n", 2),
    ],
    ids=["out of a string", "decorator", "last line gone", "a second copy", "lambda", "another class"],
)
def test_a_function_whose_code_changed_is_in_scope_whichever_lines_did(
    repo: Path, old: str, new: str, line: int
) -> None:
    (repo / "m.py").write_text(old)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "old", "--no-gpg-sign")
    (repo / "m.py").write_text(new)
    assert Scope(tuple(entries(repo, "HEAD"))).contains("m.py", line)


def test_a_file_whose_old_text_cannot_be_parsed_is_in_scope_as_a_whole(repo: Path) -> None:
    (repo / "m.py").write_text("def f(:\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "old", "--no-gpg-sign")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    assert entries(repo, "HEAD") == [("/m.py", None)]


def test_a_function_that_only_moved_is_not_in_scope(repo: Path) -> None:
    (repo / "m.py").write_text("def f():\n    return 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "old", "--no-gpg-sign")
    (repo / "m.py").write_text("x = 1\n\n\ndef f():\n    return 1\n")
    assert not Scope(tuple(entries(repo, "HEAD"))).overlaps("m.py", 4, 5)


def commits(repo: Path) -> tuple[str, str]:
    """Two more commits; m.py changes in the first. Their parents' ids: (before the change, after it)."""
    ids: list[str] = []
    for text in ("x = 1\n", "x = 2\n"):
        (repo / "m.py").write_text(text)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", text, "--no-gpg-sign")
        ids.append(git_output(repo, "rev-parse", "HEAD").decode().strip())
    return ids[0], ids[1]


@pytest.mark.parametrize(
    ("ref", "other"), [("trunk", "tag"), ("trunk~0", "tag"), ("origin/main", "tag"), ("origin/main", "branch")]
)
def test_a_base_with_two_meanings_is_refused(repo: Path, ref: str, other: str) -> None:
    old, new = commits(repo)
    name = ref.partition("~")[0]
    real = "refs/remotes/origin/main" if name == "origin/main" else "refs/heads/trunk"
    git(repo, "update-ref", real, old)
    assert entries(repo, ref) == [("/m.py", (1, 1))]
    git(repo, "config", "core.warnAmbiguousRefs", "false")
    git(repo, "update-ref", f"refs/{'tags' if other == 'tag' else 'heads'}/{name}", new)
    with pytest.raises(ValueError, match="more than one ref is called"):
        entries(repo, ref)
    assert entries(repo, real) == [("/m.py", (1, 1))]


def test_replaced_and_grafted_commits_do_not_move_the_base(repo: Path) -> None:
    old, new = commits(repo)
    git(repo, "replace", old, new)
    assert entries(repo, old) == [("/m.py", (1, 1))]
    git(repo, "replace", "-d", old)
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(f"{new} {new}\n")
    assert entries(repo, "HEAD~1") == [("/m.py", (1, 1))]


def test_old_text_with_carriage_returns_is_compared_line_by_line(repo: Path) -> None:
    (repo / "m.py").write_bytes(b"x = 1\ry = 2\r\nz = 3\r")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "cr", "--no-gpg-sign")
    (repo / "m.py").write_text("x = 1\ny = 2\nz = 4\n")
    assert entries(repo, "HEAD") == [("/m.py", (3, 3))]


def test_a_base_with_two_meanings_is_refused_with_how_to_say_which(repo: Path) -> None:
    old, new = commits(repo)
    git(repo, "update-ref", "refs/heads/trunk", old)
    git(repo, "update-ref", "refs/tags/trunk", new)
    message = (
        "^--changed: more than one ref is called 'trunk': use refs/heads/..., refs/remotes/... or a full commit id$"
    )
    with pytest.raises(ValueError, match=message):
        entries(repo, "trunk")
