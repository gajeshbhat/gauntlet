"""Builders for the Python plugin tests."""

import subprocess
from collections.abc import Mapping
from pathlib import Path


def tree(root: Path, files: Mapping[str, str]) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)  # the gates list sources through it
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def commit_all(root: Path) -> None:
    """A fixture repository's first commit: `gauntlet run` fingerprints HEAD."""
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["add", "-A"], [*who, "commit", "-q", "--allow-empty", "-m", "x", "--no-gpg-sign"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
