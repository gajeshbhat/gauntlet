"""The fixed, pinned commands that produce the Python artifacts in the sandbox.

The helper scripts run as `python3 -I -c`: isolated mode keeps the working directory (the project) off the import
path, so a project file called `re.py` or `json.py` cannot stand in for the standard library's.
"""

from dataclasses import dataclass

IMAGE = "ghcr.io/astral-sh/uv:python3.12-bookworm"  # for an OpenShell sandbox
DESELECTED = "deselected "  # how RUN_MUTMUT reports, on stderr, the tests it left out
LEFT_OUT = "left-out-tests.txt"  # those lines, kept for the evidence report
COVERAGE = "coverage.json"
MUTATION = "mutmut-results.txt"
ARTIFACTS = (COVERAGE, MUTATION)  # every file the checks read
PYTEST_COV = "pytest-cov==7.1.0"
COVERAGE_PY = "coverage==7.18.0"
MUTMUT = "mutmut==3.8.1"
# The private copy has no git history, so projects that read their version from git (setuptools-scm, hatch-vcs) cannot
# build without one.
ENV = (("SETUPTOOLS_SCM_PRETEND_VERSION", "0.0.0"),)

# coverage.py reads this instead of any configuration of the repository's, which could exclude code. `(?!)` matches
# nothing: it also turns off the built-in exclusions (`pragma: no cover`, `if TYPE_CHECKING:`). The data file is a
# fresh one, so that `--cov-append` finds nothing to add to.
COVERAGE_RC = "coveragerc"
OWNED_COVERAGE = "[run]\ndata_file = .gauntlet-out/.coverage\n[report]\nexclude_lines =\n    (?!)\n"


@dataclass(frozen=True)
class Step:
    name: str
    argv: tuple[str, ...]
    capture: str | None = None  # write the step's stdout to this artifact
    timeout: int = 1800
    must_pass: bool = True
    env: tuple[tuple[str, str], ...] = ()


# Every mutmut command runs through this: `OWNED_MUTMUT <src> <count> <file>... <mutmut arguments>`. The repository's
# own mutmut settings could skip code or turn every mutant into a timeout, so none is read; mutmut mutates exactly the
# files listed. Everything else is only copied, so that tests find their data.
# A failing test, or one that times out, only catches a mutant if it passes without one. So the first time a mutant
# needs a set of tests, that set first runs on the unchanged code: the same way, with the same limits and order, and
# twice at once, because mutants run in parallel. If it fails, or pytest cannot find the tests, its mutants are
# `suspicious`, which is not caught.
# Pinned with mutmut: it replaces private functions, and stops if one is gone.
OWNED_MUTMUT = """
import glob, os, sys
from mutmut import configuration
configuration._config_reader
src, end = sys.argv[1], 3 + int(sys.argv[2])
files, sys.argv[1:] = sys.argv[3:end], sys.argv[end:]
values = {
    "source_paths": sorted({f.split("/")[0] for f in files}) if src == "." else [src],
    "only_mutate": [glob.escape(f) for f in files],
    "also_copy": sorted(set(os.listdir()) - {".git", ".venv", ".gauntlet-out", "mutants"}),
}
configuration._config_reader = lambda: values.get
from mutmut.runners.harness import BadTestExecutionCommandsException, PytestRunner
from mutmut.workers.isolation import ForkRunner, MutantResult
submit, run_tests, passes = ForkRunner.submit, PytestRunner.run_tests, {}
SUSPICIOUS = 35
def run_tests_or_suspicious(self, **kwargs):
    try:
        return run_tests(self, **kwargs)
    except BadTestExecutionCommandsException:
        return SUSPICIOUS
def submit_if_tests_pass(self, mutant, tests, *limits):
    tests = sorted(tests)
    key = tuple(tests)
    if tests and key not in passes:
        control = ForkRunner(2, self.test_runner)
        for _ in range(2):
            submit(control, "", tests, *limits)
        passes[key] = not any([os.waitpid(pid, 0)[1] for pid in control._running])
    if not tests or passes[key]:
        submit(self, mutant, tests, *limits)
    else:
        self._no_tests_results.append(MutantResult(mutant, SUSPICIOUS, 0.0))
PytestRunner.run_tests, ForkRunner.submit = run_tests_or_suspicious, submit_if_tests_pass
from mutmut.__main__ import cli
cli()
""".strip()


# mutmut stops at the first test that fails under its instrumentation (a pickling or recursion-depth test, say; in its
# stats run or its clean run) and then checks no mutant. Rerun with each such test deselected, a parametrized one whole:
# fewer tests can only lower the score, never flatter it. Coverage stays off: a run of a few tests that misses the
# project's `--cov-fail-under` would count as a caught mutant.
RUN_MUTMUT = """
import os, re, shlex, subprocess, sys
deselected = []
for _ in range(21):
    options = " ".join(["--no-cov", *(shlex.quote(f"--deselect={test}") for test in deselected)])
    done = subprocess.run(sys.argv[1:], env={**os.environ, "PYTEST_ADDOPTS": options}, capture_output=True, text=True)
    print(done.stdout, end="")
    seen = done.stdout + done.stderr
    new = {t for t in re.findall(r"^FAILED ([^\\s\\[]+)", seen, re.M)} - set(deselected)
    if not re.search("failed to collect stats|Failed to run clean test", seen) or not new:
        break
    deselected += sorted(new)
    print("deselected " + ", ".join(sorted(new)), file=sys.stderr)
print(done.stderr, end="", file=sys.stderr)
sys.exit(done.returncode)
""".strip()


# `mutmut results` only names the mutants. Add to each survivor the line it changed (from `mutmut show`), so the
# report says which check is missing: `<mutant>: survived<TAB><old line> -> <new line>`. The first 500, 8 at a time.
# Its arguments are the mutmut command.
RESULTS_MUTMUT = """
import re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
def mutmut(*args):
    return subprocess.run([*sys.argv[1:], *args], capture_output=True, text=True)
done = mutmut("results", "--all", "true")
if done.returncode:
    print(done.stderr, end="", file=sys.stderr)
    sys.exit(done.returncode)
lines = done.stdout.splitlines()
def detail(line):
    diff = mutmut("show", line.strip().partition(": ")[0]).stdout
    sides = [re.search(f"^{mark}(?!{mark}{mark})(.*)$", diff, re.M) for mark in ("-", "[+]")]
    return f"{line}\\t{' -> '.join(' '.join(side[1].split()) for side in sides)}" if all(sides) else line
survivors = [line for line in lines if line.endswith(": survived")][:500]
with ThreadPoolExecutor(8) as pool:
    shown = dict(zip(survivors, pool.map(detail, survivors)))
print("\\n".join(shown.get(line, line) for line in lines))
""".strip()


def _tests(src: str, project: str, out: str) -> Step:
    uv = ("uv", "run", "--project", project, "--with", PYTEST_COV, "--with", COVERAGE_PY)
    # The project's own threshold counts its own exclusions, which are off here: gauntlet judges coverage by CRAP.
    owned = (f"--cov-config={out}/{COVERAGE_RC}", "--cov-fail-under=0")
    report = f"--cov-report=json:{out}/{COVERAGE}"
    return Step("tests", (*uv, "pytest", "-q", f"--cov={src}", "--cov-branch", report, *owned), timeout=3600, env=ENV)


def _mutmut(src: str, project: str, files: tuple[str, ...]) -> list[Step]:
    uv = ("uv", "run", "--project", project, "--with", PYTEST_COV, "--with", MUTMUT)
    mutmut = ("python3", "-I", "-c", OWNED_MUTMUT, src, str(len(files)), *files)
    run = ("python3", "-I", "-c", RUN_MUTMUT, *uv, *mutmut, "run")
    results = (*uv, "python3", "-I", "-c", RESULTS_MUTMUT, *mutmut)
    return [
        Step("mutation", run, timeout=7200, must_pass=False, env=ENV),
        Step("mutation-results", results, MUTATION, env=ENV),
    ]


def steps(src: str, project: str, out: str, files: tuple[str, ...]) -> list[Step]:
    return [_tests(src, project, out), *_mutmut(src, project, files)]
