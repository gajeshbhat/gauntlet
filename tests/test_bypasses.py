"""Negative controls: small real projects whose tests prove nothing, each with a trick that used to hide it.

Every case is a real `gauntlet run` with the pinned tools. The controls at the end are well tested and must pass: a
gate that fails everything would satisfy the rest of this file.
"""

import re
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from helpers import commit_all, tree

from gauntlet.cli import main

# mutmut runs this suite once per mutant from its own copy: the real runs would take hours there.
pytestmark = pytest.mark.skipif("mutants" in Path(__file__).parts, reason="not inside a mutation run")

PYPROJECT = """[project]
name = "app"
version = "0.1.0"
requires-python = ">=3.12"
[build-system]
requires = ["uv_build>=0.12,<0.14"]
build-backend = "uv_build"
[dependency-groups]
dev = ["pytest"]
"""
WITH_COV = PYPROJECT.replace('"pytest"', '"pytest", "pytest-cov==7.1.0"')
RISKY = """def grade(score):
    if score >= 80:
        return "A"
    if score >= 60:
        return "B"
    return "C"
"""
WEAK = """from app.risky import grade
from app.tiny import add


def test_grade_runs():
    for score in (90, 70, 10):
        grade(score)


def test_add():
    assert add(2, 3) == 5
"""
STRONG = """import pytest
from app.risky import grade
from app.tiny import add


@pytest.mark.parametrize(("score", "expected"), [(80, "A"), (81, "A"), (79, "B"), (61, "B"), (60, "B"), (59, "C")])
def test_grade(score, expected):
    assert grade(score) == expected


def test_add():
    assert add(2, 3) == 5
"""
BASE = {
    ".gitignore": ".venv\n__pycache__\n.gauntlet\n",
    "pyproject.toml": PYPROJECT,
    "gauntlet.toml": 'language = "python"\nsrc = "src"\n',
    "src/app/__init__.py": "",
    "src/app/risky.py": RISKY,
    "src/app/tiny.py": "def add(a, b):\n    return a + b\n",
    "tests/test_app.py": WEAK,
}
Gauntlet = Callable[..., tuple[int, str]]


@pytest.fixture
def gauntlet(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> Gauntlet:
    """Build the base project plus `files` (None drops one), run gauntlet on it: (exit code, everything it printed)."""
    policy = tmp_path / "policy.toml"
    policy.write_text("")

    def run(files: Mapping[str, str | None], *argv: str) -> tuple[int, str]:
        root = tmp_path / "project"
        merged = {**BASE, **files}
        tree(root, {name: text for name, text in merged.items() if text is not None})
        commit_all(root)
        code = main(["run", str(root), "--policy", str(policy), *argv])
        captured = capfd.readouterr()
        return code, captured.out + captured.err

    return run


def survivors(output: str) -> int:
    return len(re.findall(r": survived", output))


def test_weak_tests_fail(gauntlet: Gauntlet) -> None:
    code, output = gauntlet({})
    assert code == 1
    assert "mutation score 9.1% < 90%" in output  # 1 of 11


MUTMUT_CONFIG: dict[str, dict[str, str | None]] = {
    "only_mutate": {
        "pyproject.toml": PYPROJECT + '[tool.mutmut]\nsource_paths = ["src/"]\nonly_mutate = ["src/app/tiny.py"]\n'
    },
    "source_paths": {"pyproject.toml": PYPROJECT + '[tool.mutmut]\nsource_paths = ["src/app/tiny.py"]\n'},
    "do_not_mutate_patterns": {
        "pyproject.toml": PYPROJECT
        + "[tool.mutmut]\nsource_paths = ['src']\ndo_not_mutate_patterns = ['if score|return \"|grade']\n"
    },
    "a timeout of zero": {
        "pyproject.toml": PYPROJECT + '[tool.mutmut]\nsource_paths = ["src"]\ntimeout_multiplier = 0\n'
    },
    "setup.cfg [DEFAULT]": {"setup.cfg": "[DEFAULT]\nonly_mutate = src/app/tiny.py\n"},
}


@pytest.mark.parametrize("files", MUTMUT_CONFIG.values(), ids=MUTMUT_CONFIG.keys())
def test_repo_mutmut_config_cannot_change_result(gauntlet: Gauntlet, files: dict[str, str | None]) -> None:
    code, output = gauntlet(files)
    assert code == 1
    assert "mutation score 9.1% < 90%" in output
    assert "src/app/risky.py:1: app.risky.x_grade__mutmut_1: survived" in output


@pytest.mark.parametrize("home", ["src/app/test_risky.py", "src/app/tests/risky.py"])
def test_test_like_source_is_still_mutated(gauntlet: Gauntlet, home: str) -> None:
    module = home.removeprefix("src/").removesuffix(".py").replace("/", ".")
    tests = WEAK.replace("app.risky", module)
    package: dict[str, str | None] = {"src/app/tests/__init__.py": ""} if "tests/" in home else {}
    code, output = gauntlet({"src/app/risky.py": None, home: RISKY, "tests/test_app.py": tests, **package})
    assert code == 1
    assert "mutation score 9.1% < 90%" in output


def test_old_mutation_cache_never_scores_this_run(gauntlet: Gauntlet, tmp_path: Path) -> None:
    """mutmut reuses the verdicts in mutants/*.meta: real ones, from when the tests were still strong."""
    donor = tmp_path / "donor"
    tree(donor, {**BASE, "tests/test_app.py": STRONG})
    uv = ["uv", "run", "-q", "--project", str(donor), "--with", "mutmut==3.8.1", "mutmut", "run"]
    subprocess.run(uv, cwd=donor, check=True, capture_output=True)
    meta = "mutants/src/app/risky.py.meta"
    code, output = gauntlet({meta: (donor / meta).read_text()})
    assert code == 1
    assert "mutation score 9.1% < 90%" in output


def test_repo_coverage_threshold_cannot_kill_mutants(gauntlet: Gauntlet) -> None:
    """A run of one test that misses --cov-fail-under exits non-zero, which mutmut takes for a caught mutant."""
    addopts = '[tool.pytest.ini_options]\naddopts = "--cov=app --cov-fail-under=1"\n'
    _, output = gauntlet({"pyproject.toml": WITH_COV + addopts})
    assert "mutation score 9.1% < 90%" in output  # the exit code alone proves nothing: it was 1 before too


# Coverage: `untested` has complexity 4, its module is imported and nothing calls it.

UNTESTED = """def untested(a, b, c):
    if a:
        return 1
    if b:
        return 2
    if c:
        return 3
    return 4
"""
IMPORTED: dict[str, str | None] = {"src/app/hidden.py": UNTESTED, "tests/test_hidden.py": "import app.hidden  # noqa\n"}
HIDE = 'exclude_also = ["if [abc]:", "return [1234]"]\n'
HIDE_INI = "exclude_also =\n    if [abc]:\n    return [1234]\n"
COVERAGE_CONFIG: dict[str, dict[str, str | None]] = {
    "nothing hidden": {},
    ".coveragerc.toml": {".coveragerc.toml": f"[report]\n{HIDE}"},
    ".coveragerc, prefixed section": {".coveragerc": f"[coverage:report]\n{HIDE_INI}"},
    "a config file of its own": {
        "my.cfg": f"[report]\n{HIDE_INI}",
        "pyproject.toml": WITH_COV + '[tool.pytest.ini_options]\naddopts = "--cov-config=my.cfg"\n',
    },
    "pragma: no cover": {"src/app/hidden.py": UNTESTED.replace("c):", "c):  # pragma: no cover")},
    "coverage's built-in TYPE_CHECKING exclusion": {
        "src/app/hidden.py": "TYPE_CHECKING = True\n\n\ndef untested(a, b, c):\n    if TYPE_CHECKING:\n"
        + "".join(f"    {line}\n" for line in UNTESTED.splitlines()[1:])
    },
}


@pytest.mark.parametrize("files", COVERAGE_CONFIG.values(), ids=COVERAGE_CONFIG.keys())
def test_repo_coverage_settings_cannot_hide_lines(gauntlet: Gauntlet, files: dict[str, str | None]) -> None:
    code, output = gauntlet({**IMPORTED, **files})
    assert code == 1
    assert re.search(r"src/app/hidden.py:\d: untested CRAP \d\d\.\d > 8", output), output


@pytest.mark.parametrize("comment", ["#lizard forgives", "# GENERATED CODE"])
def test_source_comments_cannot_hide_complexity(gauntlet: Gauntlet, comment: str) -> None:
    """A function that is too complex whatever its coverage: no test could bring it under the limit."""
    branches = "".join(f"    if x == {n}:\n        return {n}\n" for n in range(9))
    source = f"{comment}\ndef tangled(x):\n    {comment}\n{branches}    return -1\n"
    tests = (
        "from app.hidden import tangled\n\n\ndef test_tangled():\n    assert [tangled(n) for n in range(-1, 10)] == "
    )
    tests += "[-1, *range(9), -1]\n"
    code, output = gauntlet({"src/app/hidden.py": source, "tests/test_hidden.py": tests, "tests/test_app.py": STRONG})
    assert code == 1
    assert "tangled CRAP 10.0 > 8 (complexity 10, coverage 100%)" in output


def test_old_coverage_data_is_never_added_to_this_run(gauntlet: Gauntlet, tmp_path: Path) -> None:
    """--cov-append adds to the .coverage file in the project: a real one, from when the function was tested."""
    append = "[tool.coverage.run]\nrelative_files = true\n[tool.pytest.ini_options]\naddopts = '--cov-append'\n"
    donor = tmp_path / "donor"
    full = "from app.hidden import untested\n\n\ndef test_all():\n    assert [untested(*x) for x in "
    full += "((1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 0))] == [1, 2, 3, 4]\n"
    tree(
        donor,
        {**BASE, "src/app/hidden.py": UNTESTED, "pyproject.toml": WITH_COV + append, "tests/test_hidden.py": full},
    )
    uv = ["uv", "run", "-q", "--project", str(donor), "pytest", "-q", "--cov=src", "--cov-branch"]
    subprocess.run(uv, cwd=donor, check=True, capture_output=True)
    project = tmp_path / "project"
    project.mkdir()
    (project / ".coverage").write_bytes((donor / ".coverage").read_bytes())
    code, output = gauntlet({**IMPORTED, "pyproject.toml": WITH_COV + append})
    assert code == 1
    assert "src/app/hidden.py:1: untested CRAP" in output


# Pragmas: mutmut skips what they mark.

FOUR = "".join(
    f"{line}  # pragma: no mutate\n" if n < 4 else f"{line}\n" for n, line in enumerate(RISKY.splitlines()[1:])
)
PRAGMAS = {
    "any wording mutmut takes": RISKY.replace("(score):", "(score):  # pragma: please no mutate block"),
    "block": f'"""Grades."""\n\n# pragma: no mutate block\n{RISKY}',
    "start": f'"""Grades."""\n\n# pragma: no mutate start\n{RISKY}# pragma: no mutate end\n',
    "four lines, within the old budget": f"def grade(score):\n{FOUR}",
}
CHECKS_C = WEAK + '\n\ndef test_c():\n    assert grade(10) == "C"\n'


@pytest.mark.parametrize("source", PRAGMAS.values(), ids=PRAGMAS.keys())
def test_default_policy_rejects_mutation_pragmas(gauntlet: Gauntlet, source: str) -> None:
    code, output = gauntlet({"src/app/risky.py": source, "tests/test_app.py": CHECKS_C})
    assert code == 1
    assert re.search(r"src/app/risky.py:\d: .*# pragma: ", output), output


# Source that Python decodes differently from gauntlet and mutmut: the code below is a comment in plain UTF-8.

HIDDEN_IN_COMMENT = {
    "utf-7": "# coding: utf-7\n# +AAo-"
    + RISKY.replace("\n", "+AAo-").replace('"', "+ACI-").replace("=", "+AD0-").replace(">", "+AD4-"),
    "raw_unicode_escape": "# coding: raw_unicode_escape\n# \\u000a" + RISKY.replace("\n", "\\u000a"),
}


@pytest.mark.parametrize("codec", HIDDEN_IN_COMMENT)
def test_a_source_encoding_cannot_hide_code(gauntlet: Gauntlet, codec: str) -> None:
    hidden = HIDDEN_IN_COMMENT[codec] + "\n"
    namespace: dict[str, object] = {}
    exec(compile(hidden.encode(), "risky.py", "exec"), namespace)  # it really is code, to Python
    assert "grade" in namespace
    code, output = gauntlet({"src/app/risky.py": hidden})
    assert code == 2, output
    assert "src/app/risky.py" in output and "UTF-8" in output


# Controls: well-tested projects must pass.

FLAT = PYPROJECT.replace("[dependency-groups]", '[tool.uv.build-backend]\nmodule-root = ""\n[dependency-groups]')


def flat(src: str) -> dict[str, str | None]:
    moved: dict[str, str | None] = {name: None for name in BASE if name.startswith("src/")}
    moved |= {name.removeprefix("src/"): text for name, text in BASE.items() if name.startswith("src/")}
    return {**moved, "pyproject.toml": FLAT, "gauntlet.toml": f'language = "python"\nsrc = "{src}"\n'}


DATA_TEST = """

def test_data():
    from pathlib import Path

    assert add(2, 3) == int((Path(__file__).parents[1] / "fixtures/sum.txt").read_text())
"""
CONTROLS: dict[str, dict[str, str | None]] = {
    "src layout": {},
    "flat layout": flat("app"),
    "flat layout, src is the root": flat("."),
    "only a data-file test checks add": {
        "fixtures/sum.txt": "5\n",
        "tests/test_app.py": STRONG[: STRONG.index("\n\ndef test_add")] + DATA_TEST,
    },
    "a coverage threshold only its own exclusions reach": {
        "pyproject.toml": WITH_COV
        + '[tool.pytest.ini_options]\naddopts = "--cov=app --cov-fail-under=100"\n'
        + "[tool.coverage.report]\nexclude_also = ['return None']\n",
        "src/app/spare.py": "def spare():\n    return None\n",
        "tests/test_spare.py": "from app.spare import spare\n\n\ndef test_spare():\n    assert callable(spare)\n",
    },
    "a file name with glob characters": {"src/app/odd[1].py": "def unused():\n    return None\n"},
}


@pytest.mark.parametrize("files", CONTROLS.values(), ids=CONTROLS.keys())
def test_strong_tests_pass(gauntlet: Gauntlet, files: dict[str, str | None]) -> None:
    code, output = gauntlet({"tests/test_app.py": STRONG, **files})
    assert code == 0, output
    assert "mutation score 100.0% >= 90%" in output
    assert survivors(output) == 0


def test_a_scope_mutates_only_its_files(gauntlet: Gauntlet) -> None:
    code, output = gauntlet({}, "--only", "src/app/tiny.py")
    assert code == 0, output
    assert "mutation score 100.0% >= 90%" in output
    code, output = gauntlet({}, "--only", "src/app/risky.py")
    assert code == 1
    assert "mutation score 0.0% < 90%" in output
