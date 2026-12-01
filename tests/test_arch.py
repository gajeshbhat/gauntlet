"""The layer check, with grimp in its own process as in a real run."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import tree

from gauntlet import arch, layers
from gauntlet.arch import check, import_base

LAYERS = ("app.web", "app.service", "app.domain")  # outermost first
EMPTY = {f"app/{name}__init__.py": "" for name in ("", "web/", "service/", "domain/")}


def violations(root: Path, files: dict[str, str], order: tuple[str, ...] = LAYERS) -> list[str]:
    tree(root, {**EMPTY, **files})
    return check(root, ".", order).violations


def test_inward_and_same_layer_imports_are_allowed(tmp_path: Path) -> None:
    files = {
        "app/web/views.py": "from app.service import logic\nfrom app.domain import model\n",
        "app/service/logic.py": "from ..domain import model\nfrom . import other\n",
        "app/service/other.py": "",
        "app/domain/model.py": "import json\n",
    }
    tree(tmp_path, {**EMPTY, **files})
    result = check(tmp_path, ".", LAYERS)
    assert (result.modules, result.violations) == (8, [])
    # An empty list could also mean that no import was seen: the same code under the opposite order must fail.
    assert len(check(tmp_path, ".", LAYERS[::-1]).violations) == 3


@pytest.mark.parametrize(
    "line",
    ["from app.web import views", "import app.web.views as v", "from ..web.views import x", "from ..web import views",
     "def f():\n    from app.web import views", "if TYPE_CHECKING:\n    import app.web.views"],
)  # fmt: skip
def test_an_outward_import_is_a_violation_however_it_is_written(tmp_path: Path, line: str) -> None:
    (found,) = violations(tmp_path, {"app/domain/model.py": f"\n{line}\n", "app/web/views.py": "x = 1\n"})
    number = 2 + line.count("\n")
    chain = "(app.domain.model -> app.web.views)"
    assert found == f"app/domain/model.py:{number}: app.domain imports outer layer app.web {chain}"


def test_an_import_in_a_package_is_reported_in_its_init_file(tmp_path: Path) -> None:
    (found,) = violations(tmp_path, {"app/domain/__init__.py": "import app.web\n"})
    assert found.startswith("app/domain/__init__.py:1: ")


def test_an_indirect_import_is_a_violation_through_every_way_there(tmp_path: Path) -> None:
    files = {"app/a.py": "import app.web\n", "app/b.py": "import app.a\n"}
    files |= {"app/domain/m.py": "import app.b\n", "app/domain/n.py": "import os\nimport app.b\n"}
    assert violations(tmp_path, files) == [
        f"app/domain/{name}.py:{line}: app.domain imports outer layer app.web (app.domain.{name} -> app.b -> app.a -> app.web)"
        for name, line in (("m", 1), ("n", 2))
    ]


def test_none_of_the_projects_code_or_configuration_is_used(tmp_path: Path) -> None:
    marker = tmp_path / "executed"
    boom = f"open({str(marker)!r}, 'w')\nraise SystemExit('ran')\n"
    files = {
        "app/__init__.py": boom,
        "app/domain/m.py": "import app.web\n" + boom,
        "json.py": boom,  # never instead of the standard library's
        "conftest.py": boom,
        ".importlinter": "[importlinter]\nroot_package=app\n[importlinter:contract:1]\nname=x\ntype=layers\n"
        "layers=\n  app.domain\nignore_imports=\n  app.domain.m -> app.web\n",
    }
    assert len(violations(tmp_path, files)) == 1
    assert not marker.exists()
    assert not (tmp_path / ".grimp_cache").exists()


@pytest.mark.parametrize(
    ("order", "why"),
    [
        (("app.web", "app.nope"), "no such module: app.nope"),
        (("nope.web",), "or another one has its name: nope"),
        (("json.decoder",), "or another one has its name: json"),
        (("grimp.domain",), "or another one has its name: grimp"),
        (("single",), "or another one has its name: single"),  # a module, not a package
    ],
)
def test_layers_that_are_not_the_projects_own_are_an_error_not_a_pass(
    tmp_path: Path, order: tuple[str, ...], why: str
) -> None:
    decoys = {f"{name}/__init__.py": "" for name in ("json", "grimp")}
    decoys |= {"json/decoder.py": "", "grimp/domain.py": "", "single.py": ""}
    with pytest.raises(ValueError, match=f"^cannot check the layers: .*{why}$"):
        violations(tmp_path, decoys, order)


def test_source_that_cannot_be_parsed_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="^cannot check the layers: "):
        violations(tmp_path, {"app/domain/m.py": "def (\n"})


def test_a_check_that_says_nothing_or_hangs_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def silent(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:  # noqa: ARG001
        return subprocess.CompletedProcess([], 1, "", "")

    def hang(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(arch.subprocess, "run", silent)
    with pytest.raises(ValueError, match="^cannot check the layers: no output$"):
        check(tmp_path, ".", LAYERS)
    monkeypatch.setattr(arch.subprocess, "run", hang)
    with pytest.raises(ValueError, match="^the layer check took more than 600s$"):
        check(tmp_path, ".", LAYERS)


@pytest.mark.parametrize(
    ("src", "base"), [(".", "."), ("src", "src"), ("app", "."), ("app/web", "."), ("lib/pkg", "lib")]
)
def test_imports_start_above_a_src_that_is_itself_a_package(tmp_path: Path, src: str, base: str) -> None:
    tree(tmp_path, {**EMPTY, "src/x/__init__.py": "", "lib/pkg/__init__.py": "", "__init__.py": ""})
    assert import_base(tmp_path, src) == (tmp_path / base).resolve()


def test_a_flat_layouts_package_can_be_src(tmp_path: Path) -> None:
    tree(tmp_path, {**EMPTY, "app/domain/m.py": "import app.web\n"})
    (found,) = check(tmp_path, "app", LAYERS).violations
    assert found.startswith("app/domain/m.py:1: ")


def test_src_may_not_leave_the_project(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="escapes the project root"):
        check(tmp_path, "..", LAYERS)


def test_the_process_prints_its_report_as_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The same entry point in this process, where its coverage can be measured."""
    tree(tmp_path, {"layerdemo/__init__.py": "", "layerdemo/a.py": "", "layerdemo/b.py": "\nimport layerdemo.a\n"})
    monkeypatch.setattr(sys, "path", [*sys.path])
    layers.main([str(tmp_path), "layerdemo.a", "layerdemo.b"])
    assert sys.path[-1] == str(tmp_path)
    violation = {"source": "layerdemo.b", "target": "layerdemo.a", "chain": ["layerdemo.b", "layerdemo.a"], "line": 2}
    assert json.loads(capsys.readouterr().out) == {"modules": 3, "violations": [violation]}
    with pytest.raises(ValueError, match="^no such module: layerdemo.c$"):
        layers.main([str(tmp_path), "layerdemo.a", "layerdemo.c"])
    with pytest.raises(ValueError, match="^not a package in .*: elsewhere, json$"):
        layers.main([str(tmp_path), "json.decoder", "elsewhere.x"])
