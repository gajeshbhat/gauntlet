import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from helpers import git

from gauntlet import runner
from gauntlet.config import Config
from gauntlet.sandbox import ExecResult
from gauntlet.scope import parse
from gauntlet.steps import RESULTS_MUTMUT, RUN_MUTMUT


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "a.py").write_text("x = 1\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init", "--no-gpg-sign")
    return root


Behave = Callable[[Sequence[str], Path], ExecResult]


class FakeSandbox:
    """Pretends to run steps: `outputs` maps a step's first distinctive argv element to (code, stdout, files)."""

    def __init__(self, project: Path, behave: Behave) -> None:
        self.project, self.behave = project, behave
        self.project_dir = f"{project}/inner"  # as the commands see it, which need not be where the host keeps it
        self.fetched: list[str] = []
        self.calls: list[tuple[list[str], dict[str, str | None], int]] = []
        self.ensured = self.removed = False

    def ensure(self) -> None:
        self.ensured = True

    def exec(self, argv: Sequence[str], env: Mapping[str, str | None] | None = None, timeout: int = 600) -> ExecResult:
        self.calls.append((list(argv), dict(env or {}), timeout))
        return self.behave(list(argv), self.project)

    def fetch(self, subdir: str) -> None:
        self.fetched.append(subdir)

    def remove(self) -> None:
        self.removed = True


def python_behaviour(argv: Sequence[str], project: Path) -> ExecResult:
    out = project / runner.OUT_DIR
    if "--cov-branch" in argv:
        (out / "coverage.json").write_text(json.dumps({"files": {}}))
    if RESULTS_MUTMUT in argv:
        return ExecResult(0, "p.x_a__mutmut_1: killed\n", "")
    return ExecResult(0, "", "")


def make(
    behave: Callable[[Sequence[str], Path], ExecResult],
) -> tuple[Callable[[Path], FakeSandbox], list[FakeSandbox]]:
    made: list[FakeSandbox] = []

    def factory(project: Path) -> FakeSandbox:
        made.append(FakeSandbox(project, behave))
        return made[-1]

    return factory, made


@pytest.mark.parametrize("src", ["../x", "/abs", "a b", "a;b", "$(x)", "-rf"])
def test_the_src_must_be_a_safe_relative_path(src: str) -> None:
    with pytest.raises(ValueError, match="unsafe path"):
        runner.steps(Config(src=src), "/p", ("a.py",))


def test_without_a_scope_every_source_file_under_src_is_mutated(repo: Path) -> None:
    for name in ("pkg/b.py", "pkg2/c.py", "tests/test_a.py", "pkg/tests/test_d.py", "conftest.py", "notes.txt"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("x = 1\n")
    everything = ("a.py", "pkg/b.py", "pkg/tests/test_d.py", "pkg2/c.py")  # only the top-level tests are tests
    assert runner.to_mutate(repo, Config(src="."), parse([])) == everything
    for src in ("pkg", "pkg/", "pkg/."):
        assert runner.to_mutate(repo, Config(src=src), parse([])) == everything[1:3]
    with pytest.raises(ValueError, match=r"^nothing to mutate: no source file in scope is under src \('pkg'\)$"):
        runner.to_mutate(repo, Config(src="pkg"), parse(["pkg2/"]))


def test_a_scope_names_the_source_files_the_mutation_step_looks_at(repo: Path, tmp_path: Path) -> None:
    for name in ("b.py", "tests/test_a.py", "conftest.py", "notes.txt"):
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text("x = 1\n")
    cfg = Config()
    scope = parse(["a.py:1-1", "tests/", "conftest.py", "notes.txt", "gone.py"])
    assert runner.to_mutate(repo, cfg, scope) == ("a.py",)  # never a test, never a file that is no source
    factory, made = make(python_behaviour)
    runner.produce(repo, cfg, factory, scope)
    assert [argv[-3:] for argv, _, _ in made[0].calls if RUN_MUTMUT in argv] == [["1", "a.py", "run"]]


@pytest.mark.parametrize("only", ["tests/", "notes.txt", "gone.py"])
def test_a_scope_with_no_source_outside_the_tests_stops_before_anything_runs(
    repo: Path, tmp_path: Path, only: str
) -> None:
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("x = 1\n")
    (repo / "notes.txt").write_text("x\n")
    factory, made = make(python_behaviour)
    with pytest.raises(ValueError, match="^nothing to check: the scope touches no source file outside the tests$"):
        runner.produce(repo, Config(), factory, parse([only]))
    assert made == []


def test_each_step_is_announced_before_it_runs(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    factory, _ = make(python_behaviour)
    runner.produce(repo, Config(), factory)
    captured = capsys.readouterr()
    assert captured.err == (
        "gauntlet: tests (up to 60 min)\ngauntlet: mutation (up to 120 min)\ngauntlet: mutation-results (up to 30 min)\n"
    )
    assert captured.out == ""


def test_produce_runs_in_a_snapshot_and_returns_the_reports(repo: Path) -> None:
    factory, made = make(python_behaviour)
    produced = runner.produce(repo, Config(), factory)
    assert produced == {
        "coverage.json": b'{"files": {}}',
        "mutmut-results.txt": b"p.x_a__mutmut_1: killed\n",
        "left-out-tests.txt": b"",
    }
    (box,) = made
    assert box.ensured and box.removed
    assert box.fetched == [runner.OUT_DIR]  # results are brought back from the sandbox before it goes
    assert box.project != repo
    assert "--cov=." in box.calls[0][0]


def test_tests_left_out_of_the_mutation_run_are_named_even_when_it_succeeds(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def deselect(argv: Sequence[str], project: Path) -> ExecResult:
        if RUN_MUTMUT in argv:
            return ExecResult(0, "", "noise\ndeselected tests/test_a.py::test_x\n")
        return python_behaviour(argv, project)

    factory, _ = make(deselect)
    runner.produce(repo, Config(), factory)
    err = capsys.readouterr().err
    assert "gauntlet: mutation ran without tests that fail under mutmut: deselected tests/test_a.py::test_x\n" in err
    assert "noise" not in err


def test_the_sandbox_is_always_removed(repo: Path, tmp_path: Path) -> None:
    def boom(argv: Sequence[str], project: Path) -> ExecResult:
        return ExecResult(1, "", "tests failed")

    factory, made = make(boom)
    with pytest.raises(ValueError, match=r"step 'tests' failed \(exit 1\)"):
        runner.produce(repo, Config(), factory)
    assert made[0].removed


def test_mutation_may_fail_but_tests_may_not(repo: Path, tmp_path: Path) -> None:
    def flaky(argv: Sequence[str], project: Path) -> ExecResult:
        if RUN_MUTMUT in argv:
            return ExecResult(1, "", "survivors found")
        return python_behaviour(argv, project)

    factory, _ = make(flaky)
    assert runner.produce(repo, Config(), factory)


def test_missing_required_artifacts_are_an_error(repo: Path, tmp_path: Path) -> None:
    factory, _ = make(lambda argv, project: ExecResult(0, "", ""))
    with pytest.raises(ValueError, match="did not produce coverage.json"):
        runner.produce(repo, Config(), factory)


def test_planted_symlinks_and_oversized_artifacts_are_refused(repo: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text("secret")

    def plant(argv: Sequence[str], project: Path) -> ExecResult:
        out = project / runner.OUT_DIR
        if "--cov-branch" in argv:
            (out / "coverage.json").symlink_to(secret)
        return ExecResult(0, "p.x: killed\n", "")

    factory, _ = make(plant)
    with pytest.raises(ValueError, match="coverage.json is a symlink"):
        runner.produce(repo, Config(), factory)


def test_oversized_artifacts_are_refused(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "MAX_ARTIFACT_BYTES", 5)
    factory, _ = make(python_behaviour)
    with pytest.raises(ValueError, match="over the 5 byte limit"):
        runner.produce(repo, Config(), factory)


def test_a_file_the_tests_leave_never_stands_in_for_a_captured_artifact(repo: Path, tmp_path: Path) -> None:
    def forge(argv: Sequence[str], project: Path) -> ExecResult:
        if "--cov-branch" in argv:
            (project / runner.OUT_DIR / "mutmut-results.txt").write_text("p.x: killed\n")
        return python_behaviour(argv, project) if "--cov-branch" in argv else ExecResult(0, "", "")

    factory, _ = make(forge)
    with pytest.raises(ValueError, match=r"^the sandbox did not produce mutmut-results\.txt$"):
        runner.produce(repo, Config(), factory)


def test_the_snapshot_directory_is_cleaned_up(repo: Path, tmp_path: Path) -> None:
    factory, made = make(python_behaviour)
    runner.produce(repo, Config(), factory)
    assert not made[0].project.exists()


def test_oversized_captured_output_is_refused(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        runner, "MAX_ARTIFACT_BYTES", 20
    )  # coverage.json (13 bytes) fits, the mutmut output (24) does not
    factory, _ = make(python_behaviour)
    with pytest.raises(ValueError, match=r"mutmut-results.txt is 24 bytes, over the 20 byte limit"):
        runner.produce(repo, Config(), factory)


def test_the_snapshot_lives_in_a_private_temp_directory(repo: Path, tmp_path: Path) -> None:
    factory, made = make(python_behaviour)
    runner.produce(repo, Config(), factory)
    project = made[0].project
    assert project.name == "project"
    assert project.parent.name.startswith("gauntlet-")


def test_failed_step_message_uses_stderr_then_stdout_and_keeps_the_tail(repo: Path, tmp_path: Path) -> None:
    def boom(stdout: str, stderr: str) -> Behave:
        return lambda argv, project: ExecResult(3, stdout, stderr)

    for stdout, stderr, expected in [("out only", "", "out only"), ("also", "err", "err \\| also")]:
        factory, _ = make(boom(stdout, stderr))
        with pytest.raises(ValueError, match=rf"^step 'tests' failed \(exit 3\): {expected}$"):
            runner.produce(repo, Config(), factory)
    factory, _ = make(boom("", "A" * 1500 + "B" * 2000))
    with pytest.raises(ValueError, match="B{2000}$") as e:
        runner.produce(repo, Config(), factory)
    assert "A" not in str(e.value).split(": ", 1)[1]


def test_a_step_that_prints_nothing_stores_nothing(repo: Path, tmp_path: Path) -> None:
    def quiet(argv: Sequence[str], project: Path) -> ExecResult:
        if "--cov-branch" in argv:
            (project / runner.OUT_DIR / "coverage.json").write_text("{}")
        return ExecResult(0, "", "")

    factory, _ = make(quiet)
    with pytest.raises(ValueError, match=r"^the sandbox did not produce mutmut-results\.txt$"):
        runner.produce(repo, Config(), factory)


def test_the_stale_report_is_removed_by_the_sandbox_right_before_the_mutation_step(repo: Path, tmp_path: Path) -> None:
    factory, made = make(python_behaviour)
    runner.produce(repo, Config(), factory)
    calls = made[0].calls
    removal = next(i for i, c in enumerate(calls) if c[0][0] == "rm")
    inner = f"{made[0].project}/inner"
    assert calls[removal][0][3:] == [
        f"{inner}/{name}" for name in (".gauntlet-out/mutmut-results.txt", "mutants", "mutmut-stats.json", "a.py.meta")
    ]
    assert RUN_MUTMUT in calls[removal + 1][0]  # the mutation run follows at once
    assert calls[removal][1:] == ({}, 60) and calls[removal][0][:2] == ["rm", "-rf"]


def test_a_failed_report_removal_stops_the_run(repo: Path, tmp_path: Path) -> None:
    factory, _ = make(lambda argv, project: ExecResult(1 if argv[0] == "rm" else 0, "", "read-only file system"))
    with pytest.raises(ValueError, match="could not clear the old mutation report: read-only file system"):
        runner.produce(repo, Config(), factory)


def test_a_symlinked_output_directory_is_refused_before_anything_is_read(repo: Path, tmp_path: Path) -> None:
    host = tmp_path / "host"
    host.mkdir()
    (host / "coverage.json").write_text('{"files": {}}')

    def behave(argv: Sequence[str], project: Path) -> ExecResult:
        if "--cov-branch" in argv:  # the tests replace .gauntlet-out with a link to a host directory
            shutil.rmtree(project / runner.OUT_DIR)
            (project / runner.OUT_DIR).symlink_to(host)
        return ExecResult(0, "", "")

    factory, _ = make(behave)
    with pytest.raises(ValueError, match=r"\.gauntlet-out is a symlink"):
        runner.produce(repo, Config(), factory)


def test_a_sandbox_that_fails_to_start_is_still_removed(repo: Path, tmp_path: Path) -> None:
    class Broken(FakeSandbox):
        def ensure(self) -> None:
            raise ValueError("cannot start")

    made: list[Broken] = []

    def factory(project: Path) -> Broken:
        made.append(Broken(project, python_behaviour))
        return made[-1]

    with pytest.raises(ValueError, match="cannot start"):
        runner.produce(repo, Config(), factory)
    assert made[0].removed and not made[0].calls


def test_coverage_is_given_gauntlets_configuration_before_anything_runs(repo: Path, tmp_path: Path) -> None:
    seen: list[str] = []

    def behave(argv: Sequence[str], project: Path) -> ExecResult:
        if "--cov-branch" in argv:
            seen.append((project / runner.OUT_DIR / "coveragerc").read_text())
        return python_behaviour(argv, project)

    factory, _ = make(behave)
    runner.produce(repo, Config(), factory)
    assert seen == ["[run]\ndata_file = .gauntlet-out/.coverage\n[report]\nexclude_lines =\n    (?!)\n"]


def test_the_steps_are_told_where_the_project_and_its_output_are(repo: Path) -> None:
    factory, made = make(python_behaviour)
    runner.produce(repo, Config(), factory)
    argv = made[0].calls[0][0]
    inner = made[0].project_dir
    assert f"--cov-report=json:{inner}/.gauntlet-out/coverage.json" in argv
    assert argv[argv.index("--project") + 1] == inner


def test_each_step_gets_its_own_environment_and_time_limit(repo: Path) -> None:
    factory, made = make(python_behaviour)
    runner.produce(repo, Config(), factory)
    tests, mutation, results = [c for c in made[0].calls if c[0][0] != "rm"]
    env = {"SETUPTOOLS_SCM_PRETEND_VERSION": "0.0.0"}
    assert [(c[1], c[2]) for c in (tests, mutation, results)] == [(env, 3600), (env, 7200), (env, 1800)]


def test_every_test_left_out_is_on_a_line_of_its_own(repo: Path) -> None:
    def deselect(argv: Sequence[str], project: Path) -> ExecResult:
        if RUN_MUTMUT in argv:
            return ExecResult(0, "", "deselected a\ndeselected b\n")
        return python_behaviour(argv, project)

    factory, _ = make(deselect)
    assert runner.produce(repo, Config(), factory)["left-out-tests.txt"] == b"deselected a\ndeselected b\n"


def test_a_report_exactly_at_the_size_limit_is_accepted(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "MAX_ARTIFACT_BYTES", len(b"p.x_a__mutmut_1: killed\n"))
    factory, _ = make(python_behaviour)
    assert runner.produce(repo, Config(), factory)


def test_an_oversized_written_report_is_named(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def large(argv: Sequence[str], project: Path) -> ExecResult:
        done = python_behaviour(argv, project)
        if "--cov-branch" in argv:
            (project / runner.OUT_DIR / "coverage.json").write_text("{}" + " " * 98)
        return done

    monkeypatch.setattr(runner, "MAX_ARTIFACT_BYTES", 50)  # the captured report, 24 bytes, fits
    factory, _ = make(large)
    with pytest.raises(ValueError, match=r"^coverage\.json is 100 bytes, over the 50 byte limit$"):
        runner.produce(repo, Config(), factory)


def test_every_missing_report_is_named(repo: Path) -> None:
    factory, _ = make(lambda argv, project: ExecResult(0, "", ""))
    with pytest.raises(ValueError, match=r"^the sandbox did not produce coverage\.json, mutmut-results\.txt$"):
        runner.produce(repo, Config(), factory)
