from collections.abc import Callable
from pathlib import Path

import pytest
from helpers import git


@pytest.fixture(autouse=True)
def isolated_policy(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read the developer's real ~/.config/gauntlet/policy.toml."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))


@pytest.fixture
def gitrepo(tmp_path: Path) -> Path:
    """`tmp_path` as a repository: the gates list the sources through it."""
    git(tmp_path, "init", "-q")
    return tmp_path


@pytest.fixture
def write_policy(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    def write(text: str) -> Path:
        path = tmp_path_factory.mktemp("policy") / "policy.toml"
        path.write_text(text)
        return path

    return write
