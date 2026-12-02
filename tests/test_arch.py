"""The layer check, with the real grimp."""

from pathlib import Path

import pytest
from helpers import tree

from gauntlet import arch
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


@pytest.mark.parametrize(
    "files",
    [
        {"app/domain/sub/m.py": "import app.web\n"},  # no __init__.py: Python imports it all the same
        {"app/domain/m.py": "import helper.x\n", "helper/__init__.py": "", "helper/x.py": "import app.web\n"},
        {"app/domain/m.py": "import helper.x\n", "helper/x.py": "import app.web\n"},
        {"app/domain/m.py": "import helper\n", "helper.py": "import app.web\n"},
    ],
    ids=["folder without __init__", "another package", "another folder without __init__", "single-file module"],
)
def test_no_layout_hides_a_way_to_an_outer_layer(tmp_path: Path, files: dict[str, str]) -> None:
    (found,) = violations(tmp_path, files)
    assert found.startswith(f"{next(iter(files))}:1: app.domain imports outer layer app.web (app.domain.")


def test_a_single_file_module_can_be_a_layer_and_is_reported_under_its_own_name(tmp_path: Path) -> None:
    files = {"web.py": "", "domain.py": "\nimport web\n"}
    (found,) = violations(tmp_path, files, ("web", "domain"))
    assert found == "domain.py:2: domain imports outer layer web (domain -> web)"


def test_only_source_git_lists_is_read_never_through_a_link_out_of_the_project(tmp_path: Path) -> None:
    root, outside = tmp_path / "root", tmp_path / "outside"
    tree(root, {**EMPTY, ".gitignore": "ignored.py\n", "app/domain/ignored.py": "import app.web\n"})
    tree(outside, {"__init__.py": "import app.web\n"})
    (root / "app" / "domain" / "linked").symlink_to(outside)
    assert check(root, ".", LAYERS).violations == []
    (root / "app" / "domain" / "link.py").symlink_to(outside / "__init__.py")
    with pytest.raises(ValueError, match="escapes the project root"):
        check(root, ".", LAYERS)


def test_source_the_other_checks_would_refuse_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="declares another encoding"):
        violations(tmp_path, {"app/domain/m.py": "# coding: utf-7\n"})


@pytest.mark.parametrize("other", ["app/domain/__init__.py", "app/domain/deep/m.py"])
def test_two_files_for_one_module_are_an_error(tmp_path: Path, other: str) -> None:
    tree(tmp_path, {"app/__init__.py": "", "app/domain.py": "", other: ""})
    with pytest.raises(ValueError, match=r"^two sources for the module app\.domain: rename one$"):
        check(tmp_path, ".", ("app.domain",))


SRC = {f"src/{name}": text for name, text in EMPTY.items()}


@pytest.mark.parametrize(
    ("imported", "files"),
    [
        ("conftest", {"conftest.py": "import app.web\n"}),
        ("tests", {"tests/helper.py": "import app.web\n"}),
        ("test", {"test/__init__.py": "import app.web\n"}),
    ],
)
@pytest.mark.parametrize("src", [".", "src"])
def test_tests_are_not_read_so_importing_them_is_an_error(
    tmp_path: Path, src: str, imported: str, files: dict[str, str]
) -> None:
    module = "app/domain/m.py" if src == "." else "src/app/domain/m.py"
    broken = {
        "tests/data/broken.py": "def (\n",
        "tests/a.py": "",
        "tests/a/__init__.py": "",
        "not-a-name/x.py": "def (\n",
    }
    tree(tmp_path, {**(EMPTY if src == "." else SRC), **broken, **files, module: ""})
    assert check(tmp_path, src, LAYERS).violations == []
    (tmp_path / module).write_text(f"import {imported}\n")
    why = f"the code imports what is not checked: {imported}$"
    with pytest.raises(ValueError, match=f"^cannot check the layers: {why}"):
        check(tmp_path, src, LAYERS)


@pytest.mark.parametrize(("ours", "theirs"), [("tests.py", "tests/x.py"), ("conftest/__init__.py", "conftest.py")])
def test_code_and_tests_with_one_name_are_an_error(tmp_path: Path, ours: str, theirs: str) -> None:
    name = theirs.partition("/")[0].removesuffix(".py")
    with pytest.raises(ValueError, match=f"^two sources for the module {name}: rename one$"):
        violations(tmp_path, {ours: "", theirs: "import app.web\n"})


@pytest.mark.parametrize("helper", ["helper.py", "helper/__init__.py"])
def test_code_next_to_src_is_followed_too(tmp_path: Path, helper: str) -> None:
    tree(tmp_path, {**SRC, "src/app/domain/m.py": "import helper\n", helper: "import app.web\n"})
    (found,) = check(tmp_path, "src", LAYERS).violations
    assert found.startswith("src/app/domain/m.py:1: ") and "(app.domain.m -> helper -> app.web)" in found


def test_a_folder_with_the_name_of_a_library_is_no_error(tmp_path: Path) -> None:
    tree(tmp_path, {**SRC, "src/app/domain/m.py": "import alembic\n", "alembic/env.py": "import app.domain\n"})
    assert check(tmp_path, "src", LAYERS).violations == []


def test_a_module_both_in_src_and_next_to_it_is_an_error(tmp_path: Path) -> None:
    tree(tmp_path, {**SRC, "app/other.py": "import app.web\n"})
    with pytest.raises(ValueError, match="^two sources for the module app: rename one$"):
        check(tmp_path, "src", LAYERS)


def test_the_init_file_at_the_top_cannot_be_imported_unseen(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="^cannot check the layers: the code imports what is not checked: __init__$"):
        violations(tmp_path, {"__init__.py": "import app.web\n", "app/domain/m.py": "import __init__\n"})


@pytest.mark.parametrize("line", ["import app.web.__init__", "from app.web import __init__"])
def test_importing_a_packages_init_file_is_importing_the_package(tmp_path: Path, line: str) -> None:
    assert len(violations(tmp_path, {"app/domain/m.py": f"{line}\n"})) == 1


def test_none_of_the_projects_code_or_configuration_is_used(tmp_path: Path) -> None:
    marker = tmp_path / "executed"
    boom = f"open({str(marker)!r}, 'w')\nraise SystemExit('ran')\n"
    files = {
        "app/__init__.py": boom,
        "app/domain/m.py": "import app.web\n" + boom,
        "conftest.py": boom,
        ".importlinter": "[importlinter]\nroot_package=app\n[importlinter:contract:1]\nname=x\ntype=layers\n"
        "layers=\n  app.domain\nignore_imports=\n  app.domain.m -> app.web\n",
    }
    assert len(violations(tmp_path, files)) == 1
    assert not marker.exists()
    assert not (tmp_path / ".grimp_cache").exists()


@pytest.mark.parametrize("missing", ["app.nope", "nope", "json", "json.decoder", "grimp"])
def test_a_layer_that_is_not_in_the_project_is_an_error_not_a_pass(tmp_path: Path, missing: str) -> None:
    with pytest.raises(ValueError, match=rf"^cannot check the layers: no such module: {missing}$"):
        violations(tmp_path, {"app/domain/m.py": "import json, grimp\n"}, ("app.web", missing))


@pytest.mark.parametrize("name", ["json", "grimp", "gauntlet"])
def test_the_projects_own_package_is_read_never_an_installed_one_with_its_name(tmp_path: Path, name: str) -> None:
    (found,) = violations(tmp_path, {"app/domain/m.py": f"import {name}\n", f"{name}.py": "import app.web\n"})
    assert f"(app.domain.m -> {name} -> app.web)" in found


def test_a_project_without_source_is_an_error(tmp_path: Path) -> None:
    tree(tmp_path, {"tests/test_a.py": ""})
    with pytest.raises(ValueError, match="^cannot check the layers: there is no source under src$"):
        check(tmp_path, ".", LAYERS)


def test_a_root_that_is_itself_a_package_and_deep_folders_without_an_init_are_read(tmp_path: Path) -> None:
    deep = "app/domain/x/y/z/m.py"
    (found,) = violations(tmp_path, {"__init__.py": "", deep: "import app.web\n"})
    assert found.startswith(f"{deep}:1: ")


def test_source_that_cannot_be_parsed_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="^cannot check the layers: "):
        violations(tmp_path, {"app/domain/m.py": "def (\n"})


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


def test_the_copy_makes_every_module_importable_as_the_project_would(tmp_path: Path) -> None:
    tree(tmp_path, {"top.py": "x = 1\n", "app/__init__.py": "y = 2\n", "app/deep/m.py": "z = 3\n", "tests/t.py": ""})
    copy = tmp_path / "copy"
    arch._copy(tmp_path, arch._modules(["top.py", "app/__init__.py", "app/deep/m.py", "tests/t.py"], ""), copy)  # pyright: ignore[reportPrivateUsage]
    files = {p.relative_to(copy).as_posix(): p.read_text() for p in copy.rglob("*") if p.is_file()}
    assert files == {
        "top/__init__.py": "x = 1\n",
        "app/__init__.py": "y = 2\n",
        "app/deep/__init__.py": "",
        "app/deep/m.py": "z = 3\n",
    }


def test_a_package_in_src_and_beside_it_is_refused_even_without_an_init_file(tmp_path: Path) -> None:
    tree(tmp_path, {"src/app/web/v.py": "", "app/deep/other.py": ""})
    with pytest.raises(ValueError, match="^two sources for the module app: rename one$"):
        check(tmp_path, "src", ("app.web",))


def test_the_errors_name_every_module(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no such module: app.nope, app.none$"):
        violations(tmp_path, {}, ("app.web", "app.nope", "app.none"))
    with pytest.raises(ValueError, match="what is not checked: conftest, tests$"):
        violations(tmp_path, {"tests/a.py": "", "conftest.py": "", "app/domain/m.py": "import conftest, tests\n"})
