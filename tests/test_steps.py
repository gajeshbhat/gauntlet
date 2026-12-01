"""The pinned commands and the small scripts they run."""

import json
import os
import subprocess
import sys
from pathlib import Path

from gauntlet.steps import OWNED_MUTMUT, RESULTS_MUTMUT, RUN_MUTMUT, Step, steps


def test_python_steps_in_full() -> None:
    uv = ("uv", "run", "--project", "/tmp/snap")
    tools = ("--with", "pytest-cov==7.1.0", "--with", "mutmut==3.8.1")
    owned = ("python3", "-I", "-c", OWNED_MUTMUT, "src", "2", "src/a.py", "src/b.py")
    env = (("SETUPTOOLS_SCM_PRETEND_VERSION", "0.0.0"),)
    assert steps("src", "/tmp/snap", "/tmp/snap/.gauntlet-out", ("src/a.py", "src/b.py")) == [
        Step("tests", (*uv, "--with", "pytest-cov==7.1.0", "--with", "coverage==7.18.0", "pytest", "-q", "--cov=src",
                       "--cov-branch", "--cov-report=json:/tmp/snap/.gauntlet-out/coverage.json",
                       "--cov-config=/tmp/snap/.gauntlet-out/coveragerc", "--cov-fail-under=0"), None, 3600, True, env),
        Step("mutation", ("python3", "-I", "-c", RUN_MUTMUT, *uv, *tools, *owned, "run"), None, 7200, False, env),
        Step("mutation-results", (*uv, *tools, "python3", "-I", "-c", RESULTS_MUTMUT, *owned),
             "mutmut-results.txt", 1800, True, env),
    ]  # fmt: skip


# A stand-in for the mutmut package: its command prints the configuration it would work with.
FAKE_CLI = """
import json, sys
from mutmut import configuration
def cli():
    get = configuration._config_reader()
    print(json.dumps([sys.argv[1:], get("source_paths", []), get("only_mutate", []), get("also_copy", []),
                      get("timeout_multiplier", 15.0), get("do_not_mutate", [])]))
"""


FAKE_HARNESS = """
class BadTestExecutionCommandsException(Exception): ...
class PytestRunner:
    def run_tests(self, **kwargs): ...
"""
FAKE_ISOLATION = """
class MutantResult: ...
class ForkServerRunner:
    def startup(self): ...
    def submit(self, mutant, tests, *limits): ...
    def _run_in_child(self, operation): ...
    def _exit_code_from_child(self, operation): ...
"""


def _owned(tmp_path: Path, configuration: str, *argv: str) -> subprocess.CompletedProcess[str]:
    package, project = tmp_path / "lib" / "mutmut", tmp_path / "project"
    package.mkdir(parents=True)
    files = {"__init__.py": "", "configuration.py": configuration, "__main__.py": FAKE_CLI}
    files |= {"runners/harness.py": FAKE_HARNESS, "workers/isolation.py": FAKE_ISOLATION, "state.py": "state = None\n"}
    for name, text in files.items():
        (package / name).parent.mkdir(exist_ok=True)
        (package / name).write_text(text)
    for name in (".git", ".venv", ".gauntlet-out", "mutants", "src", "fixtures"):
        (project / name).mkdir(parents=True)
    (project / "pyproject.toml").write_text("[tool.mutmut]\nonly_mutate = ['x.py']\ntimeout_multiplier = 0\n")
    env = {**os.environ, "PYTHONPATH": str(package.parent)}
    command = [sys.executable, "-c", OWNED_MUTMUT, *argv]
    return subprocess.run(command, cwd=project, capture_output=True, text=True, env=env)


READER = "def _config_reader():\n    raise SystemExit('the repository configuration was read')\n"


def test_mutmut_works_with_gauntlets_configuration_only(tmp_path: Path) -> None:
    done = _owned(tmp_path, READER, "src", "2", "src/a.py", "src/b[1].py", "show", "a.x_f__mutmut_1")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [
        ["show", "a.x_f__mutmut_1"],
        ["src"],
        ["src/a.py", "src/b[[]1].py"],  # mutmut takes globs: a name is matched literally
        ["fixtures", "pyproject.toml", "src"],  # data files come along; .git, environments and output do not
        15.0,  # mutmut's own default, not the repository's 0
        [],
    ]


def test_from_the_root_mutmut_walks_only_the_directories_that_hold_the_files(tmp_path: Path) -> None:
    """The root itself holds `mutants/` (a copy of a copy of a copy...) and `.venv`."""
    done = _owned(tmp_path, READER, ".", "3", "app/a.py", "app/b.py", "top.py", "run")
    assert json.loads(done.stdout)[:2] == [["run"], ["app", "top.py"]]


def test_a_mutmut_without_the_function_gauntlet_replaces_stops_the_run(tmp_path: Path) -> None:
    done = _owned(tmp_path, "def _renamed_reader(): ...\n", "src", "1", "src/a.py", "run")
    assert (done.returncode, done.stdout) == (1, "")
    assert "_config_reader" in done.stderr


FAKE_MUTMUT = """
import os, sys
if "--deselect=tests/test_a.py::test_breaks" in os.environ.get("PYTEST_ADDOPTS", ""):
    print("done")
else:
    print("FAILED tests/test_a.py::test_breaks - boom\\nfailed to collect stats. runner returned 1")
    sys.exit(1)
"""


def test_coverage_is_off_from_the_first_mutation_run() -> None:
    done = _run_mutmut([sys.executable, "-c", "import os; print(os.environ['PYTEST_ADDOPTS'])"])
    assert done.stdout == "--no-cov\n"


def _run_mutmut(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", RUN_MUTMUT, *command], capture_output=True, text=True)


def test_a_test_that_breaks_under_mutation_is_deselected_and_mutmut_retried() -> None:
    done = _run_mutmut([sys.executable, "-c", FAKE_MUTMUT])
    assert done.returncode == 0
    assert "deselected tests/test_a.py::test_breaks" in done.stderr


def test_a_failure_that_names_no_new_test_is_left_to_fail() -> None:
    done = _run_mutmut([sys.executable, "-c", "import sys; print('failed to collect stats'); sys.exit(3)"])
    assert done.returncode == 3


FAKE_CLEAN_RUN = """
import os, sys
if "--deselect=tests/test_a.py::test_flaky" in os.environ.get("PYTEST_ADDOPTS", ""):
    print("done")
else:
    print("FAILED tests/test_a.py::test_flaky - boom\\nFailed to run clean test")
    sys.exit(1)
"""


def test_a_test_that_fails_mutmut_clean_run_is_deselected_too() -> None:
    done = _run_mutmut([sys.executable, "-c", FAKE_CLEAN_RUN])
    assert done.returncode == 0
    assert "deselected tests/test_a.py::test_flaky" in done.stderr


FAKE_PARAMETRIZED = """
import os, sys
if "--deselect=tests/test_a.py::test_p " in os.environ.get("PYTEST_ADDOPTS", "") + " ":
    print("done")
else:
    print("FAILED tests/test_a.py::test_p[3-Foo] - boom\\nfailed to collect stats. runner returned 1")
    sys.exit(1)
"""


def test_a_failing_parametrized_test_is_deselected_whole_in_one_retry() -> None:
    done = _run_mutmut([sys.executable, "-c", FAKE_PARAMETRIZED])
    assert done.returncode == 0
    assert "deselected tests/test_a.py::test_p\n" in done.stderr


# A stand-in for the mutmut command: `results` prints the report, `show` a diff for the mutant it is asked about.
FAKE_RESULTS = """
import sys
DIFFS = {
    "p.x_f__mutmut_2": "# p.x_f__mutmut_2: survived\\n--- src/p.py\\n+++ src/p.py\\n@@ -1,3 +1,3 @@\\n def f(a, b):\\n"
                       "-    return a  <\\tb\\n+    return a <= b\\n-    second\\n+    pair\\n",
    "p.x_g__mutmut_1": "# p.x_g__mutmut_1: survived\\n--- src/p.py\\n+++ src/p.py\\n@@ -1,2 +1,1 @@\\n def g():\\n-    gone\\n",
}
if sys.argv[1:] == ["results", "--all", "true"]:
    print("    p.x_f__mutmut_1: killed\\n    p.x_f__mutmut_2: survived\\n    p.x_g__mutmut_1: survived\\n"
          "    p.x_h__mutmut_1: no tests\\n    p.x_i__mutmut_1: survived")
elif sys.argv[1] == "show":
    print(DIFFS.get(sys.argv[2], ""), end="")
    sys.exit(0 if sys.argv[2] in DIFFS else 1)
"""


def _results(tmp_path: Path, fake: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "mutmut.py").write_text(fake)
    mutmut = [sys.executable, str(tmp_path / "mutmut.py")]
    return subprocess.run([sys.executable, "-c", RESULTS_MUTMUT, *mutmut], capture_output=True, text=True)


def test_each_survivor_is_followed_by_the_line_it_changed(tmp_path: Path) -> None:
    done = _results(tmp_path, FAKE_RESULTS)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        "    p.x_f__mutmut_1: killed",
        "    p.x_f__mutmut_2: survived\treturn a < b -> return a <= b",  # the first changed line, spaces tidied
        "    p.x_g__mutmut_1: survived",  # a diff without both sides says nothing
        "    p.x_h__mutmut_1: no tests",
        "    p.x_i__mutmut_1: survived",  # `show` failed: the line is kept as it was
    ]


def test_a_failing_results_command_fails_the_step_with_its_message(tmp_path: Path) -> None:
    done = _results(tmp_path, "import sys; print('no mutants dir', file=sys.stderr); sys.exit(3)")
    assert (done.returncode, done.stdout, done.stderr) == (3, "", "no mutants dir\n")


def test_every_helper_runs_isolated_so_a_project_module_cannot_stand_in_for_the_standard_library(
    tmp_path: Path,
) -> None:
    """The project is the working directory, and `python3 -c` would import its `re.py` before the real one."""
    plan = steps("src", "/p", "/p/out", ("src/a.py",))
    scripts = [step.argv[i - 2 : i] for step in plan for i, arg in enumerate(step.argv) if arg == "-c"]
    assert scripts == [("python3", "-I")] * 4

    (tmp_path / "re.py").write_text("raise SystemExit('the project hijacked the helper')\n")
    hijacked = subprocess.run([sys.executable, "-c", "import re"], cwd=tmp_path, capture_output=True, text=True)
    assert "hijacked" in hijacked.stderr  # what -I prevents
    assert subprocess.run([sys.executable, "-I", "-c", "import re"], cwd=tmp_path).returncode == 0
