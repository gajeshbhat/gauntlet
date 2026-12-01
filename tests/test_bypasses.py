"""Negative controls: small real projects whose tests prove nothing, each with a trick that used to hide it.

Every case is a real `gauntlet run` with the pinned tools. The controls at the end are well tested and must pass: a
gate that fails everything would satisfy the rest of this file.
"""

import json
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


@pytest.mark.parametrize("home", ["tests/test_app.py", "src/app/test_app.py", "src/app/tests/test_app.py"])
def test_tests_next_to_the_code_do_not_raise_the_score(gauntlet: Gauntlet, home: str) -> None:
    padding = "".join(f"\n\ndef test_{n}():\n    assert add({n}, 1) == {n + 1}\n" for n in range(40))
    code, output = gauntlet({"tests/test_app.py": None, home: WEAK + padding})
    assert code == 1, output
    score = re.search(r"mutation score ([\d.]+)% < 90%", output)
    assert score and float(score[1]) <= 9.1, (
        output
    )  # 1 of 11 in tests/; elsewhere, what survives in the tests lowers it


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


def test_a_cached_verdict_next_to_the_source_is_never_used(gauntlet: Gauntlet, tmp_path: Path) -> None:
    """mutmut copies the source tree into mutants/, so a .meta file beside the source would land where it looks."""
    donor = tmp_path / "donor"
    tree(donor, {**BASE, "tests/test_app.py": STRONG})
    uv = ["uv", "run", "-q", "--project", str(donor), "--with", "mutmut==3.8.1", "mutmut", "run"]
    subprocess.run(uv, cwd=donor, check=True, capture_output=True)
    meta = (donor / "mutants/src/app/risky.py.meta").read_text()
    code, output = gauntlet({"src/app/risky.py.meta": meta})
    assert code == 1
    assert "mutation score 9.1% < 90%" in output


def test_cached_test_timings_are_never_used(gauntlet: Gauntlet) -> None:
    """Negative timings would give every mutant a time limit of zero, and a timeout counts as caught."""
    tests = {name: f"tests/test_app.py::test_{name}" for name in ("grade_runs", "add")}
    stats = {
        "tests_by_mangled_function_name": {
            "app.risky.x_grade": [tests["grade_runs"]],
            "app.tiny.x_add": [tests["add"]],
        },
        "duration_by_test": dict.fromkeys(tests.values(), -1.0),
        "stats_time": 0.1,
    }
    code, output = gauntlet({"mutmut-stats.json": json.dumps(stats)})
    assert code == 1
    assert "mutation score 9.1% < 90%" in output


def weak(grades: str, extra: str = "") -> str:
    """WEAK, with another body for the test that calls grade() and never checks it."""
    return f"{extra}{WEAK.replace(WEAK[WEAK.index('def test_grade_runs') : WEAK.index('def test_add')], grades)}"


SAVED = """import time

import pytest


@pytest.fixture(scope="module")
def saved():
    return []


"""
FAILS_ANYWAY: dict[str, dict[str, str | None]] = {
    "only when tests are picked by name": {"tests/pytest.ini": "[pytest]\nusefixtures = nope\n"},
    "a test id pytest cannot find again": {
        "tests/test_app.py": weak(
            '@pytest.mark.parametrize("score", [90, 70, 10], ids=["très bien", "bien", "passable"])\n'
            "def test_grade_runs(score):\n    grade(score)\n\n\n",
            "import pytest\n",
        )
    },
    "needs another test to run first": {
        "tests/test_app.py": (
            SAVED
            + WEAK[: WEAK.index("def test_grade_runs")]
            + "def test_add(saved):\n    saved.append(10)\n    assert add(2, 3) == 5\n\n\n"
            + "def test_grade_runs(saved):\n    for score in (90, 70, saved[0]):\n        grade(score)\n"
        )
    },
    "times out unless another test runs first": {
        "tests/test_app.py": (
            SAVED
            + WEAK[: WEAK.index("def test_grade_runs")]
            + "def test_add(saved):\n    saved.append(10)\n    assert add(2, 3) == 5\n\n\n"
            + "def test_grade_runs(saved):\n    if not saved:\n        time.sleep(18)\n"
            + "    for score in (90, 70, 10):\n        grade(score)\n"
        )
    },
    "needs the slower test to run first": {
        "tests/test_app.py": weak(
            "def test_fill(saved):\n    grade(90)\n    saved.append(10)\n    time.sleep(0.05)\n\n\n"
            "def test_use(saved):\n    for score in (90, 70, saved[0]):\n        grade(score)\n\n\n",
            SAVED,
        )
    },
    "a test id made by the code": {
        "tests/test_app.py": weak(
            "def pytest_generate_tests(metafunc):\n    if 'score' in metafunc.fixturenames:\n"
            "        metafunc.parametrize('score', [90, 70, 10], ids=[grade(s) for s in (90, 70, 10)])\n\n\n"
            "def test_grade_runs(score):\n    grade(score)\n\n\n",
        )
    },
    "clashes with itself when run in parallel": {
        "tests/test_app.py": weak(
            "def test_grade_runs():\n    os.mkdir('lock')\n    for score in (90, 70, 10):\n        grade(score)\n"
            "    time.sleep(0.5)\n    os.rmdir('lock')\n\n\n",
            "import os\nimport time\n\n",
        )
    },
}


@pytest.mark.parametrize("files", FAILS_ANYWAY.values(), ids=FAILS_ANYWAY.keys())
def test_a_test_that_fails_without_a_bug_never_catches_one(gauntlet: Gauntlet, files: dict[str, str | None]) -> None:
    code, output = gauntlet(files)
    assert code == 1, output
    score = re.search(r"mutation score ([\d.]+)% < 90%", output)
    assert score and float(score[1]) <= 9.1, output


# A library that keeps threads, as many do: in a process forked after they started, they are gone, and it waits forever.
THREADS = {
    "src/app/pool.py": "from concurrent.futures import ThreadPoolExecutor\n\nPOOL = ThreadPoolExecutor(1)\n\n\n"
    "def call(function, *args):\n    return POOL.submit(function, *args).result()\n",
    "src/app/risky.py": f"from app.pool import call\n\n\ndef grade(score):\n    return call(pick, score)\n\n\n{RISKY.replace('grade', 'pick')}",
}


def test_threads_neither_catch_bugs_nor_fail_good_tests(gauntlet: Gauntlet) -> None:
    code, output = gauntlet({**THREADS, "tests/test_app.py": WEAK})
    assert code == 1
    score = re.search(r"mutation score ([\d.]+)% < 90%", output)
    assert score and float(score[1]) < 60, output  # some mutants of the plumbing crash; none in pick is caught
    assert len(re.findall(r"x_pick__mutmut_\d+: survived", output)) == 10, output
    code, output = gauntlet({**THREADS, "tests/test_app.py": STRONG})
    assert code == 0, output
    assert "suspicious" not in output


def test_a_test_that_only_fails_under_mutmut_is_left_out_and_named(gauntlet: Gauntlet) -> None:
    odd = "\n\ndef test_where():\n    import app.risky\n\n    assert 'mutants' not in app.risky.__file__\n"
    code, output = gauntlet({"tests/test_app.py": STRONG + odd})
    assert code == 0, output
    assert "deselected tests/test_app.py::test_where" in output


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


# Code mutmut never changes: no mutant can survive there, so its absence has to fail.

NOOP = "def noop(f):\n    return f\n\n\n"


def indented(text: str, by: int = 1) -> str:
    return "".join(f"{'    ' * by}{line}\n" for line in text.splitlines())


GRADE_LAMBDA = 'lambda score: "A" if score >= 80 else "B" if score >= 60 else "C"'
UNMUTATED = {
    "decorated": f"{NOOP}@noop\n{RISKY}",
    "under an if": f"if True:\n{indented(RISKY)}",
    "nested class": f"class A:\n    class B:\n        @staticmethod\n{indented(RISKY, 2)}\n\ngrade = A.B.grade\n",
    "module-level lambda": f"grade = {GRADE_LAMBDA}\n",
    "class-level lambda": f"class A:\n    grade = staticmethod({GRADE_LAMBDA})\n\n\ngrade = A.grade\n",
    "decorated inside a function with mutants": f"{NOOP}def make():\n    @noop\n{indented(RISKY)}\n    return grade, 1\n\n\n"
    "grade = make()[0]\n",
    "a decorated copy of a mutated function": f"{NOOP}def grade(score):\n    return score + 1\n\n\nplain = grade\n\n\n@noop\n{RISKY}",
    "an enum's __init__, whatever the enum is": "class Flag:\n    pass\n\n\ndef make():\n    class Grader(Flag):\n"
    "        def __init__(self, score):\n            self.grade = 'A' if score >= 80 else 'B' if score >= 60 else 'C'\n\n"
    "    return Grader, 1\n\n\ngrade = make()[0]\n",
    "a decorator spelled with another letter": "def make():\n    @\uff53taticmethod\n"
    f"{indented(RISKY)}\n    return grade, 1\n\n\ngrade = make()[0]\n",
    "a second function with the name of a mutated one": "def grade(score):\n    return score + 1\n\n\nplain = grade\n\n\n"
    "def grade(score, high=None, low=None):\n    if score:\n        return high\n    return low\n",
}
UNMUTATED_TESTS = {
    "a second function with the name of a mutated one": "\n\ndef test_plain():\n    from app.risky import plain\n\n"
    "    assert plain(1) == 2\n",
    "decorated inside a function with mutants": "\n\ndef test_make():\n    from app.risky import make\n\n"
    "    assert make()[1] == 1\n",
    "a decorated copy of a mutated function": "\n\ndef test_plain():\n    from app.risky import plain\n\n"
    "    assert plain(1) == 2\n",
}


@pytest.mark.parametrize("shape", UNMUTATED)
def test_branching_code_without_mutants_fails(gauntlet: Gauntlet, shape: str) -> None:
    tests = WEAK + UNMUTATED_TESTS.get(shape, "")
    if "import make" not in tests and "def make()" in UNMUTATED[shape]:
        tests += "\n\ndef test_make():\n    from app.risky import make\n\n    assert make()[1] == 1\n"
    code, output = gauntlet({"src/app/risky.py": UNMUTATED[shape], "tests/test_app.py": tests})
    assert code == 1, output
    assert re.search(r"src/app/risky.py:\d+: (grade|<lambda>|__init__) has \d branch(es)? and no mutants", output), (
        output
    )


def test_narrow_src_cannot_hide_unmutated_branches(gauntlet: Gauntlet) -> None:
    moved = "from app.core.tiny import add\nfrom app.risky import sign\n\n\ndef test_sign_runs():\n    sign(1)\n    sign(-1)\n"
    code, output = gauntlet(
        {
            "gauntlet.toml": 'src = "src/app/core"\n',
            "src/app/tiny.py": None,
            "src/app/core/__init__.py": "",
            "src/app/core/tiny.py": "def add(a, b):\n    return a + b\n",
            "src/app/risky.py": "def sign(x):\n    return 1 if x > 0 else -1\n",  # simple enough for CRAP
            "tests/test_app.py": f"{moved}\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        }
    )
    assert code == 1, output
    assert "src/app/risky.py:1: sign has 1 branch and no mutants" in output, output


def test_the_policy_can_allow_some_unmutated_functions(gauntlet: Gauntlet, tmp_path: Path) -> None:
    policy = tmp_path / "policy.toml"
    files: dict[str, str | None] = {"src/app/risky.py": UNMUTATED["decorated"], "tests/test_app.py": STRONG}
    files["tests/test_noop.py"] = "from app.risky import noop\n\n\ndef test_noop():\n    assert noop(1) == 1\n"
    assert gauntlet(files)[0] == 1
    policy.write_text("max_unmutated = 1\n")
    code, output = gauntlet(files)
    assert code == 0, output
    assert "src/app/risky.py:6: grade has 2 branches and no mutants" in output  # allowed, never hidden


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
