"""Builders shared by the tests: file trees, small projects, git, and a stand-in for the gate sandbox."""

import json
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from gauntlet.errors import GauntletError
from gauntlet.policy import Policy
from gauntlet.sandbox import ExecResult
from gauntlet.steps import RESULTS_MUTMUT

BRANCHY = "def g(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(1, 8)) + "    return 0\n"


Out = pytest.CaptureFixture[str]


def project(root: Path, toml: str) -> Path:
    (root / "gauntlet.toml").write_text(toml)
    return root


def py_project(root: Path, toml: str = 'language = "python"\n', covered: bool = False) -> Path:
    git(root, "init", "-q")
    project(root, toml)
    (root / "mod.py").write_text(BRANCHY)
    missing = [] if covered else list(range(2, 17))
    executed = list(range(1, 17)) if covered else [1]
    cov = {"files": {"mod.py": {"executed_lines": executed, "missing_lines": missing}}}
    (root / "coverage.json").write_text(json.dumps(cov))
    return root


def tree(root: Path, files: Mapping[str, str]) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)  # the gates list sources through it
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def git(root: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env)


class RunSandbox:
    """Stands in for the gate sandbox: 'runs' the python steps by writing what they would have produced."""

    def __init__(self, project: Path, covered: bool = True) -> None:
        self.project, self.covered, self.removed = project, covered, False
        self.project_dir = str(project)

    def ensure(self) -> None: ...

    def exec(self, argv: Sequence[str], env: Mapping[str, str | None] | None = None, timeout: int = 600) -> ExecResult:
        out = self.project / ".gauntlet-out"
        if "--cov-branch" in argv:
            cov = {"files": {"mod.py": {"executed_lines": list(range(1, 17)), "missing_lines": []}}}
            if not self.covered:
                cov = {"files": {"mod.py": {"executed_lines": [1], "missing_lines": list(range(2, 17))}}}
            (out / "coverage.json").write_text(json.dumps(cov))
        if RESULTS_MUTMUT in argv:
            return ExecResult(0, "p.x: killed\n" * 9 + "p.y: survived\n", "")
        return ExecResult(0, "", "")

    def fetch(self, subdir: str) -> None: ...

    def remove(self) -> None:
        self.removed = True


def sandbox_factory(covered: bool = True) -> Callable[[Path, Policy], RunSandbox]:
    return lambda project, policy: RunSandbox(project, covered)  # noqa: ARG005


def committed_py_project(root: Path, toml: str = 'language = "python"\n') -> Path:
    git(root, "init", "-q")
    project(root, toml)
    (root / "mod.py").write_text(BRANCHY)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x", "--no-gpg-sign")
    return root


class BrokenSandbox:
    """A sandbox that cannot start, like an OpenShell gateway that is down."""

    def __init__(self, project: Path) -> None:
        self.project, self.project_dir = project, str(project)

    def ensure(self) -> None:
        raise GauntletError("cannot start an OpenShell sandbox: boom")

    def exec(self, argv: Sequence[str], env: Mapping[str, str | None] | None = None, timeout: int = 600) -> ExecResult:
        raise AssertionError("never started")

    def fetch(self, subdir: str) -> None: ...

    def remove(self) -> None: ...


def broken_sandbox(project: Path, policy: Policy) -> BrokenSandbox:  # noqa: ARG001
    return BrokenSandbox(project)


def commit_all(root: Path) -> None:
    """A fixture repository's first commit: `gauntlet run` fingerprints HEAD."""
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["add", "-A"], [*who, "commit", "-q", "--allow-empty", "-m", "x", "--no-gpg-sign"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
