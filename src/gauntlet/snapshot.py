"""A private copy of the working tree (tracked + untracked, minus ignored) for the commands to work in.

They never touch the real checkout, so they cannot edit the source mid-run.
"""

import shutil
from pathlib import Path

from gauntlet.errors import GauntletError
from gauntlet.provenance import listed
from gauntlet.safefs import inside

MAX_BYTES = 500_000_000
MAX_FILES = 200_000


def snapshot(source: Path, dest: Path, max_bytes: int = MAX_BYTES, max_files: int = MAX_FILES) -> None:
    if dest.exists() and any(dest.iterdir()):
        raise GauntletError(f"{dest} is not empty")
    names = listed(source)
    if len(names) > max_files:
        raise GauntletError(f"{source} has more than {max_files} files")
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest.chmod(0o700)
    total = 0
    for name in names:
        if not (source / name).exists():  # tracked but deleted in the working tree
            continue
        src = inside(source, name)  # resolves symlinks; refuses any that leave the repo
        if src.is_dir():  # git does not list what is inside, so copied code would run without being checked
            raise GauntletError(f"{name} is a link to a directory or a submodule, which gauntlet does not support")
        total += src.stat().st_size
        if total > max_bytes:
            raise GauntletError(f"{source} is over the {max_bytes} byte limit")
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
