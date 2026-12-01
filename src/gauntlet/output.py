"""`.gauntlet/`: what a run leaves for people to read. gauntlet itself never reads any of it back."""

from collections.abc import Mapping
from pathlib import Path

from gauntlet.errors import GauntletError
from gauntlet.steps import ARTIFACTS, LEFT_OUT

FOLDER = ".gauntlet"
EVIDENCE = "EVIDENCE.md"
RESULTS = "results.json"
IGNORE = ".gitignore"


def _folder(root: Path) -> Path:
    folder = root / FOLDER
    if folder.is_symlink():  # it would have us delete and write files somewhere else
        raise GauntletError(f"{folder} is a symlink")
    return folder


def clear(root: Path) -> None:
    """Remove the last run's files, and nothing else in the folder."""
    for name in (EVIDENCE, RESULTS, LEFT_OUT, *ARTIFACTS):
        (_folder(root) / name).unlink(missing_ok=True)


def write(root: Path, files: Mapping[str, bytes]) -> Path:
    folder = _folder(root)
    folder.mkdir(exist_ok=True)
    for name, data in {IGNORE: b"*\n", **files}.items():  # git ignores the folder, so it is never part of the source
        (folder / name).unlink(missing_ok=True)  # never write through a symlink
        (folder / name).write_bytes(data)
    return folder
