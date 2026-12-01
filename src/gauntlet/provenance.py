"""Which files are the project's source, and a fingerprint of them: a run whose source changed meanwhile is void.

Git is only asked for names (HEAD, tracked and untracked paths); file contents are hashed here, so no diff, textconv or
clean/smudge filter ever runs, whatever the repository's config or .gitattributes say.
"""

import hashlib
import os
import re
import stat
import subprocess
from pathlib import Path

from gauntlet.errors import GauntletError

TESTS = re.compile(r"^(tests?/|conftest\.py$)")  # only the top-level test dir: a name inside src/ cannot opt out
SAFE_GIT = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.warnAmbiguousRefs=true"]
GIT_ENV = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/nonexistent",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_ATTR_NOSYSTEM": "1",
    "GIT_NO_REPLACE_OBJECTS": "1",  # with the next one: a commit means what its id says
    "GIT_GRAFT_FILE": "/dev/null",
    "LC_ALL": "C",  # changed.py reads a warning
    # A partial clone fetches missing objects by running a program its own configuration names: never fetch, and
    # (for a git too old to know the first) allow no transport.
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "",
}


def run_git(source: Path, *args: str, stdin: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    """Run git on `source` with a scrubbed environment and no repo-configured hooks."""
    command = ["git", *SAFE_GIT, "-C", str(source), *args]
    return subprocess.run(command, input=stdin, capture_output=True, env=GIT_ENV)


def git_output(source: Path, *args: str, stdin: bytes = b"") -> bytes:
    done = run_git(source, *args, stdin=stdin)
    if done.returncode != 0:
        raise GauntletError(f"{source} is not a git repository (or git refused to read it)")
    return done.stdout


def _digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _entry(path: Path) -> bytes:
    """What identifies a file's state: its type, executable bit and bytes (a symlink's own target, never followed)."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return b"deleted"
    executable = b"x" if info.st_mode & stat.S_IXUSR else b"-"
    if stat.S_ISLNK(info.st_mode):
        return b"l" + executable + os.readlink(path).encode()
    if stat.S_ISDIR(info.st_mode):  # a submodule or embedded repository: fingerprint it too
        return b"d" + fingerprint(path).encode() if (path / ".git").exists() else b"d"  # empty: just that it is there
    return b"f" + executable + _digest(path).encode()


def listed(source: Path) -> list[str]:
    """Sorted names of the tracked and untracked (non-ignored) files."""
    raw = git_output(source, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".")
    return sorted({n.decode() for n in raw.split(b"\0") if n})


TEST_LIKE = re.compile(r"(^|/)(tests?/|conftest\.py$|test_[^/]*\.py$|[^/]*_test\.py$)")


def is_test(name: str) -> bool:
    return TESTS.search(name) is not None


def looks_like_test(name: str) -> bool:
    """Whether pytest would probably collect it. Never a reason to check it less: anyone can pick a name."""
    return TEST_LIKE.search(name) is not None


def source_files(source: Path) -> list[str]:
    """The listed regular Python files: the same set the fingerprint and the snapshot cover.

    Taking names from git, not from a directory walk, leaves nothing to hide in a folder called `venv` or `vendor`.
    """
    return [n for n in listed(source) if n.endswith(".py") and (source / n).is_file()]


def fingerprint(source: Path) -> str:
    """Hash of HEAD plus the state of every tracked and untracked (non-ignored) file."""
    h = hashlib.sha256()
    h.update(git_output(source, "rev-parse", "HEAD"))
    for name in listed(source):
        h.update(name.encode() + b"\0" + _entry(source / name) + b"\0")
    return h.hexdigest()
