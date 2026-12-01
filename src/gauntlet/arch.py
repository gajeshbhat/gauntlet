"""Layer check: no module may import one of an outer layer, directly or through other modules.

`layers` is outermost first (e.g. app.web, app.service, app.domain); each is a package or a module.

grimp, import-linter's engine, reads the imports and never runs the code. But it skips folders without an
`__init__.py`, cannot start from a single-file module, follows links, and looks for packages among the installed ones.
So it is only shown a copy of the files git lists, read like any other source, in which every folder has an
`__init__.py` and every top-level module is a package. The finder that points it there uses grimp's internal settings:
it is pinned for that, and the tests fail if it stops working.
"""

import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import grimp
from grimp.application.config import settings
from grimp.application.ports.filesystem import AbstractFileSystem
from grimp.application.ports.packagefinder import AbstractPackageFinder

from gauntlet.errors import GauntletError
from gauntlet.provenance import is_test, source_files
from gauntlet.safefs import MAX_SOURCE_BYTES, inside, read_text

INIT = "__init__.py"
UNREAD = "__init__"  # `import __init__` is the file at the top of the import path, which is not in the copy


@dataclass(frozen=True)
class ArchResult:
    modules: int
    violations: list[str]


def import_base(root: Path, src: str) -> Path:
    """The directory the project's imports start from: `src`, or above it when `src` is itself a package."""
    base, top = inside(root, src), root.resolve()
    while base != top and (base / INIT).is_file():
        base = base.parent
    return base


def _name(rel: str, prefix: str) -> str:
    """The module a file is, imported from `prefix` if it is below it, else from the project root; "" if from neither.

    Tests can import both. The `__init__.py` at either place is no module: see UNREAD."""
    parts = PurePosixPath(rel.removeprefix(prefix)).with_suffix("").parts
    parts = parts[:-1] if parts[-1] == "__init__" else parts
    return ".".join(parts) if all(part.isidentifier() for part in parts) else ""


def _modules(names: Iterable[str], prefix: str) -> dict[str, str]:
    """The source file of every module of the project outside its tests."""
    found: dict[str, str] = {}
    for rel in names:
        module = "" if is_test(rel) else _name(rel, prefix)
        if module in found:
            raise GauntletError(f"two sources for the module {module}: rename one")
        if module:
            found[module] = rel
    return found


def _refuse_shared_names(modules: dict[str, str], unread: set[str], prefix: str) -> None:
    """Which of two things with one name an import means depends on the import path, so neither may go unseen."""
    inside_src = {m.partition(".")[0] for m, rel in modules.items() if rel.startswith(prefix)}
    beside_src = {m.partition(".")[0] for m, rel in modules.items() if not rel.startswith(prefix)}
    for name in sorted((inside_src & beside_src) | (unread & (inside_src | beside_src))):
        raise GauntletError(f"two sources for the module {name}: rename one")


def _parents(module: str) -> list[str]:
    parts = module.split(".")
    return [".".join(parts[:n]) for n in range(1, len(parts))]


def _packages(modules: dict[str, str]) -> set[str]:
    """Every module that others are in, every one that is an `__init__.py`, and every top-level one."""
    above = {parent for module in modules for parent in _parents(module)}
    inits = {module for module, rel in modules.items() if rel.endswith(f"/{INIT}")}
    for package in sorted((above & set(modules)) - inits):  # pkg.py next to pkg/: Python imports only one of them
        raise GauntletError(f"two sources for the module {package}: rename one")
    return above | inits | {module for module in modules if "." not in module}


def _copy(root: Path, modules: dict[str, str], base: Path) -> None:
    packages = _packages(modules)
    for package in packages:
        folder = base / package.replace(".", "/")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / INIT).touch()
    for module, rel in modules.items():
        path = base / module.replace(".", "/")
        target = path / INIT if module in packages else path.with_suffix(".py")
        target.write_text(read_text(inside(root, rel), MAX_SOURCE_BYTES), encoding="utf-8")


class _Finder(AbstractPackageFinder):
    """Finds packages in the copy only. grimp's own finder asks Python, which could answer with an installed one."""

    def __init__(self, base: Path) -> None:
        self.base = base

    def determine_package_directories(self, package_name: str, file_system: AbstractFileSystem) -> set[str]:  # noqa: ARG002
        return {str(self.base / package_name)}


def _graph(base: Path, unread: set[str], layers: tuple[str, ...]) -> grimp.ImportGraph:
    """The imports of every package in `base`. `unread` are the top-level names of the code that is not in it."""
    packages = sorted(p.name for p in base.iterdir())
    if not packages:
        raise GauntletError("there is no source under src")
    settings.configure(PACKAGE_FINDER=_Finder(base))
    built = grimp.build_graph(*packages, include_external_packages=True, cache_dir=None)
    missing = [layer for layer in layers if layer not in built.modules or built.is_module_squashed(layer)]
    if missing:
        raise GauntletError(f"no such module: {', '.join(missing)}")
    imported = sorted(unread & built.modules)
    if imported:
        raise GauntletError(f"the code imports what is not checked: {', '.join(imported)}")
    return built


def _violations(built: grimp.ImportGraph, layers: tuple[str, ...], modules: dict[str, str]) -> list[str]:
    """One line per way an inner layer reaches an outer one, at the first import of the chain."""
    found: list[str] = []
    for dep in built.find_illegal_dependencies_for_layers(layers=layers):
        for route in dep.routes:
            for head in route.heads:
                chain = [head, *route.middle, min(route.tails)]
                imports = built.get_import_details(importer=chain[0], imported=chain[1])
                where = f"{modules[head]}:{min(d['line_number'] for d in imports)}"
                found.append(f"{where}: {dep.importer} imports outer layer {dep.imported} ({' -> '.join(chain)})")
    return sorted(found)


def check(root: Path, src: str, layers: tuple[str, ...]) -> ArchResult:
    start = import_base(root, src).relative_to(root.resolve()).as_posix()
    prefix = "" if start == "." else f"{start}/"
    names = source_files(root)
    modules = _modules(names, prefix)
    unread = {UNREAD, *(PurePosixPath(n).parts[0].removesuffix(".py") for n in names if is_test(n))}
    _refuse_shared_names(modules, unread, prefix)
    with tempfile.TemporaryDirectory(prefix="gauntlet-layers-") as tmp:
        _copy(root, modules, Path(tmp))
        try:
            built = _graph(Path(tmp), unread, layers)
            found = _violations(built, layers, modules)
        except Exception as e:  # grimp's own errors, for source it cannot parse or layers that overlap
            raise GauntletError(f"cannot check the layers: {e}") from None
    return ArchResult(sum(not built.is_module_squashed(m) for m in built.modules), found)
