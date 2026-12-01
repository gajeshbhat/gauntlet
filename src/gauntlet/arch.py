"""Layer check: no module may import one of an outer layer, directly or through other modules.

`layers` is outermost first (e.g. app.web, app.service, app.domain); each is a package or a module in one.
"""

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gauntlet.errors import GauntletError
from gauntlet.safefs import inside

TIMEOUT = 600
MAIN = "import sys; from gauntlet.layers import main; main(sys.argv[1:])"


@dataclass(frozen=True)
class ArchResult:
    modules: int
    violations: list[str]


def import_base(root: Path, src: str) -> Path:
    """The directory the project's imports start from: `src`, or above it when `src` is itself a package."""
    base, top = inside(root, src), root.resolve()
    while base != top and (base / "__init__.py").is_file():
        base = base.parent
    return base


def _file(base: Path, module: str) -> Path:
    path = base / module.replace(".", "/")
    return path / "__init__.py" if path.is_dir() else path.with_suffix(".py")


def _analyse(base: Path, layers: tuple[str, ...]) -> dict[str, Any]:
    command = [sys.executable, "-I", "-c", MAIN, str(base), *layers]
    try:
        done = subprocess.run(command, cwd=base, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise GauntletError(f"the layer check took more than {TIMEOUT}s") from None
    if done.returncode != 0:
        why = (done.stderr.strip() or "no output").splitlines()[-1]
        raise GauntletError(f"cannot check the layers: {why}")
    return json.loads(done.stdout)


def check(root: Path, src: str, layers: tuple[str, ...]) -> ArchResult:
    base = import_base(root, src)
    report = _analyse(base, layers)
    found: list[str] = []
    for v in report["violations"]:
        path = _file(base, v["chain"][0]).relative_to(root.resolve())
        through = f" ({' -> '.join(v['chain'])})"
        found.append(f"{path}:{v['line']}: {v['source']} imports outer layer {v['target']}{through}")
    return ArchResult(report["modules"], found)
