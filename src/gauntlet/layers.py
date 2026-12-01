"""Which imports break the layers, worked out by grimp (import-linter's engine) without importing any of the code.

arch.py runs `main` in a process of its own, in Python's isolated mode: grimp finds packages through sys.path, and BASE
is the project's. It comes last, so nothing in the project can stand in for grimp or the standard library; a package
that is found anywhere else is an error.
"""

import json
import sys
from collections.abc import Sequence
from importlib.util import find_spec
from pathlib import Path

import grimp


def _is_ours(package: str, base: Path) -> bool:
    spec = find_spec(package)
    places = list(spec.submodule_search_locations or ()) if spec else []
    return [Path(p).resolve() for p in places] == [(base / package).resolve()]


def graph(base: Path, layers: Sequence[str]) -> grimp.ImportGraph:
    packages = sorted({layer.partition(".")[0] for layer in layers})
    strangers = [p for p in packages if not _is_ours(p, base)]
    if strangers:
        raise ValueError(f"not a package in {base}, or another one has its name: {', '.join(strangers)}")
    built = grimp.build_graph(*packages, cache_dir=None)
    missing = [layer for layer in layers if layer not in built.modules]
    if missing:
        raise ValueError(f"no such module: {', '.join(missing)}")
    return built


def _line(built: grimp.ImportGraph, importer: str, imported: str) -> int:
    return min(d["line_number"] for d in built.get_import_details(importer=importer, imported=imported))


def violations(built: grimp.ImportGraph, layers: Sequence[str]) -> list[dict[str, object]]:
    """One entry per way an inner layer reaches an outer one: the chain of imports, and the line of its first one."""
    found: list[dict[str, object]] = []
    for dep in built.find_illegal_dependencies_for_layers(layers=layers):
        for route in dep.routes:
            for head in route.heads:
                chain = [head, *route.middle, min(route.tails)]
                line = _line(built, chain[0], chain[1])
                found.append({"source": dep.importer, "target": dep.imported, "chain": chain, "line": line})
    return sorted(found, key=lambda v: str((v["chain"], v["source"])))


def main(argv: Sequence[str]) -> None:
    base, layers = Path(argv[0]), argv[1:]
    sys.path.append(str(base))
    built = graph(base, layers)
    print(json.dumps({"modules": len(built.modules), "violations": violations(built, layers)}))
