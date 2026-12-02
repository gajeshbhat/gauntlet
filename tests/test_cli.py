"""`gauntlet run` and `gauntlet pin`, with a stand-in for the sandbox (the real tools: test_bypasses.py)."""

import hashlib
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import version
from pathlib import Path

import pytest
from helpers import BRANCHY, Out, RunSandbox, broken_sandbox, commit_all, committed_py_project, sandbox_factory

from gauntlet import cli, output
from gauntlet.cli import main
from gauntlet.openshell import OpenShellSandbox
from gauntlet.policy import Policy
from gauntlet.provenance import fingerprint
from gauntlet.sandbox import ExecResult, LocalSandbox
from gauntlet.steps import IMAGE, RUN_MUTMUT

WritePolicy = Callable[[str], Path]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A committed project whose one function is fully covered and has 9 of 10 mutants caught."""
    monkeypatch.setattr(cli, "MAKE_SANDBOX", sandbox_factory())
    (tmp_path / "repo").mkdir()
    return committed_py_project(tmp_path / "repo", "")


def write(root: Path, files: Mapping[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    commit_all(root)


def results(root: Path) -> dict[str, dict[str, object]]:
    return {r["gate"]: r for r in json.loads((root / ".gauntlet" / "results.json").read_text())}


# ---- usage and errors
@pytest.mark.parametrize(
    "argv",
    [[], ["bogus"], ["check"], ["stamp"], ["init"], ["clean"], ["run", "--artifacts", "x"], ["run", "--source", "x"],
     ["run", "--out", "x"], ["run", "--report", "x"], ["pin", "--only", "x"], ["pin", "--changed"],
     ["pin", "--sandbox", "local"], ["run", "--sandbox", "docker"]],
)  # fmt: skip
def test_only_run_and_pin_exist_each_with_its_own_options(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as e:
        main(argv)
    assert e.value.code == 2


def test_usage_and_version(capsys: Out) -> None:
    for flag in ("--help", "--version"):
        with pytest.raises(SystemExit) as e:
            main([flag])
        assert e.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: gauntlet")
    assert out.endswith(f"gauntlet {version('gauntlet')}\n")


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ValueError("Expecting value"), "gauntlet: malformed input: Expecting value\n"),
        (TypeError("bad"), "gauntlet: malformed input: bad\n"),
        (KeyError("files"), "gauntlet: malformed input, missing 'files'\n"),
        (OSError("disk"), "gauntlet: disk\n"),
        (RuntimeError("odd"), "gauntlet: unexpected RuntimeError: odd\n"),
        (RecursionError("deep"), "gauntlet: unexpected RecursionError: deep\n"),
    ],
)
def test_errors_are_prefixed_and_exit_2(
    monkeypatch: pytest.MonkeyPatch, capsys: Out, error: Exception, message: str
) -> None:
    def boom(args: object) -> int:
        raise error

    monkeypatch.setattr(cli, "_dispatch", boom)
    assert main(["run"]) == 2
    assert capsys.readouterr().err == message


def test_a_directory_that_is_no_repository_is_an_error(tmp_path: Path, capsys: Out) -> None:
    assert main(["run", str(tmp_path)]) == 2
    assert "is not a git repository" in capsys.readouterr().err


def test_bad_scope_is_an_error(root: Path, capsys: Out) -> None:
    assert main(["run", str(root), "--only", "x.py:9-1"]) == 2
    assert "bad scope entry" in capsys.readouterr().err


# ---- a run
def test_a_run_needs_no_config_and_reports_every_check(root: Path, capsys: Out) -> None:
    (root / "gauntlet.toml").unlink()
    assert main(["run", str(root)]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "arch: skipped (no layers configured)",
        "crap: 1 function(s) checked, 0 over CRAP 8",
        "exclusions: 0 `no mutate` comment(s) (budget 0), 0 block or start/end (never allowed)",
        "mod.py:1: mod.x_g__mutmut_10: survived",
        "mutation score 90.0% >= 90%",
        "unmutated: 0 branching function(s) without mutants (budget 0)",
        f"evidence: {root / '.gauntlet' / 'EVIDENCE.md'}",
    ]
    assert "gauntlet: mutating the code under '.'" in captured.err
    assert "none (no gauntlet.toml: defaults)" in (root / ".gauntlet" / "EVIDENCE.md").read_text()


def test_the_root_defaults_to_the_current_directory(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(root)
    assert main(["run"]) == 0


def test_results_json_has_every_field(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "MAKE_SANDBOX", sandbox_factory(covered=False))
    write(root, {"gauntlet.toml": ""})
    assert main(["run", str(root)]) == 1
    text = (root / ".gauntlet" / "results.json").read_text()
    assert text.startswith('[\n  {\n    "gate": "arch",\n') and text.endswith("]\n")
    assert list(results(root).values()) == [
        {"gate": "arch", "ok": True, "summary": "arch: skipped (no layers configured)", "findings": [], "stats": {},
         "skipped": True},
        {"gate": "crap", "ok": False, "summary": "crap: 1 function(s) checked, 1 over CRAP 8",
         "findings": ["mod.py:1: g CRAP 60.7 > 8 (complexity 8, coverage 6%)"],
         "stats": {"functions": 1, "over": 1}, "skipped": False},
        {"gate": "exclusions", "ok": True,
         "summary": "exclusions: 0 `no mutate` comment(s) (budget 0), 0 block or start/end (never allowed)",
         "findings": [], "stats": {"single": 0, "regions": 0}, "skipped": False},
        {"gate": "mutation", "ok": True, "summary": "mutation score 90.0% >= 90%", "findings": ["mod.py:1: mod.x_g__mutmut_10: survived"],
         "stats": {"score": 90.0, "caught": 9, "total": 10}, "skipped": False},
        {"gate": "unmutated", "ok": True, "summary": "unmutated: 0 branching function(s) without mutants (budget 0)",
         "findings": [], "stats": {"functions": 0}, "skipped": False},
    ]  # fmt: skip


def test_the_mutation_floor_is_enforced(root: Path, capsys: Out, write_policy: WritePolicy) -> None:
    assert main(["run", str(root), "--policy", str(write_policy("mutation_floor = 91\n"))]) == 1
    assert "mutation score 90.0% < 91%" in capsys.readouterr().out


def test_a_scope_that_touches_no_function_is_an_error(root: Path, capsys: Out) -> None:
    assert main(["run", str(root), "--only", "mod.py:500-600"]) == 2
    assert capsys.readouterr().err.endswith("gauntlet: no functions were evaluated: the scope touches none\n")


def answering(reply: Callable[[Sequence[str], ExecResult], ExecResult]) -> Callable[[Path, Policy], RunSandbox]:
    """A stand-in sandbox whose every answer goes through `reply`."""

    class Box(RunSandbox):
        def exec(
            self, argv: Sequence[str], env: Mapping[str, str | None] | None = None, timeout: int = 600
        ) -> ExecResult:
            return reply(argv, super().exec(argv, env, timeout))

    return lambda project, policy: Box(project)  # noqa: ARG005


def test_a_report_that_is_not_text_is_an_error(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Out) -> None:
    class Binary(RunSandbox):
        def fetch(self, subdir: str) -> None:
            (self.project / subdir / "coverage.json").write_bytes(b"\xff\xfe")

    monkeypatch.setattr(cli, "MAKE_SANDBOX", lambda project, policy: Binary(project))  # pyright: ignore
    assert main(["run", str(root)]) == 2
    assert "malformed input: 'utf-8' codec can't decode" in capsys.readouterr().err


# ---- layers
LAYERS = 'src = "."\n[layers]\norder = ["app.web", "app.domain"]\n'
APP = {"gauntlet.toml": LAYERS, "app/__init__.py": "", "app/web.py": "", "app/domain.py": ""}


def test_layers_are_checked(root: Path, capsys: Out) -> None:
    write(root, {**APP, "app/web.py": "from app import domain\n"})
    assert main(["run", str(root)]) == 0
    assert "arch: 4 module(s) checked, 0 violation(s)" in capsys.readouterr().out


def test_layer_violation_through_unlisted_module_fails(root: Path, capsys: Out) -> None:
    write(root, {**APP, "app/helper.py": "import app.web\n", "app/domain.py": "\nfrom app import helper\n"})
    assert main(["run", str(root)]) == 1
    chain = "(app.domain -> app.helper -> app.web)"
    assert f"app/domain.py:2: app.domain imports outer layer app.web {chain}" in capsys.readouterr().out
    assert results(root)["arch"]["stats"] == {"modules": 5, "violations": 1}


def test_layers_that_do_not_exist_are_an_error(root: Path, capsys: Out) -> None:
    write(root, {"gauntlet.toml": LAYERS})
    assert main(["run", str(root)]) == 2
    assert "cannot check the layers: " in capsys.readouterr().err


def test_a_policy_can_require_layers(root: Path, capsys: Out, write_policy: WritePolicy) -> None:
    assert main(["run", str(root), "--policy", str(write_policy("require_arch = true\n"))]) == 1
    assert "arch: skipped (no layers configured)" in capsys.readouterr().out


# ---- pragmas
def test_line_pragmas_need_a_budget_from_the_policy(root: Path, capsys: Out, write_policy: WritePolicy) -> None:
    write(root, {"mod.py": BRANCHY + "x = 1  # pragma: no mutate\n"})
    assert main(["run", str(root)]) == 1
    assert "mod.py:17: x = 1  # pragma: no mutate\nexclusions: 1 `no mutate`" in capsys.readouterr().out
    assert main(["run", str(root), "--policy", str(write_policy("max_exclusions = 1\n"))]) == 0


def test_no_budget_allows_a_region_pragma(root: Path, capsys: Out, write_policy: WritePolicy) -> None:
    write(root, {"mod.py": BRANCHY + "# pragma: no mutate block\nx = 1\n"})
    assert main(["run", str(root), "--policy", str(write_policy("max_exclusions = 99\n"))]) == 1
    out = capsys.readouterr().out
    assert "mod.py:17: # pragma: no mutate block" in out
    assert "(budget 99), 1 block or start/end (never allowed)\n" in out


# ---- what a run leaves behind, and never reads back
def test_the_evidence_binds_the_results_to_the_source_the_config_and_the_command(root: Path) -> None:
    before = fingerprint(root)
    assert main(["run", str(root)]) == 0
    text = (root / ".gauntlet" / "EVIDENCE.md").read_text()
    assert f"- Source fingerprint: `{before}`" in text
    assert hashlib.sha256((root / "gauntlet.toml").read_bytes()).hexdigest() in text
    assert re.search(r"Generated \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00 by", text)
    assert "- Scope: all source\n" in text
    assert f"```\ngauntlet run {root}\n```" in text
    assert fingerprint(root) == before  # the folder ignores itself: a run never makes the next one stale
    names = sorted(p.name for p in (root / ".gauntlet").iterdir())
    assert names == [
        ".gitignore",
        "EVIDENCE.md",
        "coverage.json",
        "left-out-tests.txt",
        "mutmut-results.txt",
        "results.json",
    ]


def test_run_never_reads_an_old_report(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert main(["run", str(root)]) == 0
    good = {p.name: p.read_bytes() for p in (root / ".gauntlet").iterdir()}
    monkeypatch.setattr(cli, "MAKE_SANDBOX", sandbox_factory(covered=False))
    assert main(["run", str(root)]) == 1
    for name, data in good.items():
        (root / ".gauntlet" / name).write_bytes(data)
        (root / name).write_bytes(data)  # next to the sources too
    assert main(["run", str(root)]) == 1


def test_a_run_that_stops_early_leaves_no_older_report(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert main(["run", str(root)]) == 0
    (root / ".gauntlet" / "mine.txt").write_text("keep")
    monkeypatch.setattr(cli, "MAKE_SANDBOX", broken_sandbox)
    assert main(["run", str(root)]) == 2
    assert sorted(p.name for p in (root / ".gauntlet").iterdir()) == [".gitignore", "mine.txt"]


def test_a_config_error_leaves_no_older_report_either(root: Path) -> None:
    assert main(["run", str(root)]) == 0
    (root / "gauntlet.toml").write_text("bogus = 1\n")
    assert main(["run", str(root)]) == 2
    assert not (root / ".gauntlet" / "EVIDENCE.md").exists()


def test_a_linked_output_folder_is_refused(root: Path, tmp_path: Path, capsys: Out) -> None:
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "results.json").write_text("precious")
    (root / ".gauntlet").symlink_to(victim)
    assert main(["run", str(root)]) == 2
    assert ".gauntlet is a symlink" in capsys.readouterr().err
    assert (victim / "results.json").read_text() == "precious"


def test_a_linked_output_file_is_replaced_not_followed(tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.write_text("precious")
    (tmp_path / ".gauntlet").mkdir()
    for name in (".gitignore", "EVIDENCE.md"):
        (tmp_path / ".gauntlet" / name).symlink_to(victim)
    folder = output.write(tmp_path, {"EVIDENCE.md": b"new"})
    assert (folder / "EVIDENCE.md").read_text() == "new"
    assert (folder / ".gitignore").read_text() == "*\n"
    assert victim.read_text() == "precious"


# ---- the source may not change during a run
def test_a_source_change_while_the_tests_run_voids_the_run(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Out
) -> None:
    def meddle(argv: Sequence[str], done: ExecResult) -> ExecResult:  # noqa: ARG001
        (root / "mod.py").write_text("x = 1\n" + BRANCHY)
        return done

    monkeypatch.setattr(cli, "MAKE_SANDBOX", answering(meddle))
    assert main(["run", str(root)]) == 2
    captured = capsys.readouterr()
    assert captured.err.endswith("gauntlet: source changed while the gauntlet ran; rerun it\n")
    assert captured.out == ""  # no verdict is printed for a void run
    assert not (root / ".gauntlet").exists()


def test_a_source_change_while_the_checks_read_it_voids_the_run(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Out
) -> None:
    real = cli.mutation.check

    def meddle(*args: object) -> object:
        (root / "mod.py").write_text("x = 1\n" + BRANCHY)
        return real(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(cli.mutation, "check", meddle)
    assert main(["run", str(root)]) == 2
    assert "source changed while the gauntlet ran" in capsys.readouterr().err


# ---- policy and pins
def test_the_repo_cannot_weaken_the_policy_but_the_policy_can_tighten(
    root: Path, capsys: Out, write_policy: WritePolicy
) -> None:
    assert main(["run", str(root), "--policy", str(write_policy("crap_ceiling = 7\n"))]) == 1
    assert "1 over CRAP 7" in capsys.readouterr().out
    write(root, {"gauntlet.toml": "[crap]\nmax = 50\n"})
    assert main(["run", str(root)]) == 2
    assert "weaker than the policy ceiling 8" in capsys.readouterr().err


def test_a_missing_explicit_policy_is_an_error(root: Path, tmp_path: Path, capsys: Out) -> None:
    assert main(["run", str(root), "--policy", str(tmp_path / "nope.toml")]) == 2
    assert "nope.toml" in capsys.readouterr().err


def test_a_pinned_config_may_not_change_or_disappear(root: Path, tmp_path: Path, capsys: Out) -> None:
    pol = tmp_path / "new" / "policy.toml"  # pin creates it
    assert main(["pin", str(root), "--policy", str(pol)]) == 0
    assert capsys.readouterr().out == f"pinned {root / 'gauntlet.toml'} in {pol}\n"
    assert main(["run", str(root), "--policy", str(pol)]) == 0
    (root / "gauntlet.toml").write_text("[crap]\nmax = 8\n")
    assert main(["run", str(root), "--policy", str(pol)]) == 2
    assert "changed since it was pinned" in capsys.readouterr().err
    (root / "gauntlet.toml").unlink()
    assert main(["run", str(root), "--policy", str(pol)]) == 2
    assert "gauntlet.toml is missing" in capsys.readouterr().err


def test_pin_uses_the_default_policy_and_refuses_a_bad_or_missing_config(root: Path, capsys: Out) -> None:
    assert main(["pin", str(root)]) == 0
    assert str(root / "gauntlet.toml") in cli.policy.default_path().read_text()
    (root / "gauntlet.toml").write_text("bogus = 1\n")
    assert main(["pin", str(root)]) == 2
    (root / "gauntlet.toml").unlink()
    assert main(["pin", str(root)]) == 2
    assert "gauntlet.toml" in capsys.readouterr().err


# ---- where project code runs
def test_the_policy_picks_the_sandbox(tmp_path: Path) -> None:
    box = cli.gate_sandbox(tmp_path, Policy())
    assert isinstance(box, LocalSandbox) and box.project_dir == str(tmp_path)
    isolated = cli.gate_sandbox(tmp_path, Policy(sandbox="openshell"))
    assert isinstance(isolated, OpenShellSandbox) and (isolated.image, isolated.project) == (IMAGE, tmp_path)


def test_a_local_run_says_once_that_project_code_runs_here(root: Path, capsys: Out) -> None:
    assert main(["run", str(root)]) == 0
    err = capsys.readouterr().err
    assert err.count("project code runs on this machine") == 1
    assert 'sandbox = "openshell"' in err and "--sandbox openshell" in err


def test_the_flag_beats_the_policy_and_silences_the_notice(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Out
) -> None:
    seen: list[str] = []

    def factory(project: Path, policy: Policy) -> RunSandbox:
        seen.append(policy.sandbox)
        return RunSandbox(project)

    monkeypatch.setattr(cli, "MAKE_SANDBOX", factory)
    assert main(["run", str(root), "--sandbox", "openshell"]) == 0
    assert seen == ["openshell"]
    assert "project code runs" not in capsys.readouterr().err


def test_a_sandbox_that_cannot_start_is_a_clean_error(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Out) -> None:
    monkeypatch.setattr(cli, "MAKE_SANDBOX", broken_sandbox)
    assert main(["run", str(root)]) == 2
    assert capsys.readouterr().err.endswith("gauntlet: cannot start an OpenShell sandbox: boom\n")


# ---- only what changed
def test_changed_and_only_add_up_to_the_scope(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Out) -> None:
    seen: list[list[str]] = []

    def spy(argv: Sequence[str], done: ExecResult) -> ExecResult:
        seen.append(list(argv))
        return done

    monkeypatch.setattr(cli, "MAKE_SANDBOX", answering(spy))
    (root / "mod.py").write_text(BRANCHY + "\n\ndef h():\n    return 1\n")
    assert main(["run", str(root), "--changed"]) == 2  # the stand-in has no mutant for h: nothing was proven
    assert "no mutants in scope" in capsys.readouterr().err
    assert any(argv[-4:] == [".", "1", "mod.py", "run"] for argv in seen)

    (root / "mod.py").write_text(BRANCHY.replace("return 0", "return -0"))
    assert main(["run", str(root), "--changed"]) == 0
    evidence = root / ".gauntlet" / "EVIDENCE.md"
    assert "- Scope: /mod.py:16-16, /mod.py:1-16\n" in evidence.read_text()
    assert f"gauntlet run {root} --changed HEAD\n" in evidence.read_text()
    main(["run", str(root), "--only", "mod.py:1-1", "--only", "x.py", "--changed", "HEAD"])
    assert "- Scope: mod.py:1-1, x.py, /mod.py:16-16, /mod.py:1-16\n" in evidence.read_text()
    assert f"gauntlet run {root} --only mod.py:1-1 --only x.py --changed HEAD\n" in evidence.read_text()


def test_unmutated_functions_need_a_budget_from_the_policy(root: Path, capsys: Out, write_policy: WritePolicy) -> None:
    write(root, {"mod.py": BRANCHY + "pick = lambda x: x or 1\n"})
    assert main(["run", str(root)]) == 1
    out = capsys.readouterr().out
    assert "mod.py:17: <lambda> has 1 branch and no mutants\nunmutated: 1 branching function(s)" in out
    assert main(["run", str(root), "--policy", str(write_policy("max_unmutated = 1\n"))]) == 0


def test_changed_needs_a_commit_and_a_change(root: Path, capsys: Out) -> None:
    assert main(["run", str(root), "--changed", "nope"]) == 2
    assert "--changed: 'nope' is not a commit" in capsys.readouterr().err
    assert main(["run", str(root), "--changed"]) == 2
    assert capsys.readouterr().err == "gauntlet: nothing to check: no source file differs from HEAD\n"


def test_source_gauntlet_cannot_parse_stops_the_run_before_the_tests(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: Out
) -> None:
    monkeypatch.setattr(cli, "MAKE_SANDBOX", broken_sandbox)  # would say so if it were reached
    write(root, {"newer.py": "x = 1\ndef f(:\n"})
    assert main(["run", str(root)]) == 2
    python = f"{sys.version_info.major}.{sys.version_info.minor}"
    why = f"cannot analyse newer.py: SyntaxError on line 2 (gauntlet itself runs on Python {python})"
    assert capsys.readouterr().err.endswith(f"gauntlet: {why}\n")


def test_tests_left_out_of_the_mutation_run_are_in_the_evidence(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deselect(argv: Sequence[str], done: ExecResult) -> ExecResult:
        return ExecResult(0, "", "deselected tests/test_a.py::test_x\n") if RUN_MUTMUT in argv else done

    monkeypatch.setattr(cli, "MAKE_SANDBOX", answering(deselect))
    assert main(["run", str(root)]) == 0
    text = (root / ".gauntlet" / "EVIDENCE.md").read_text()
    assert "## Left out of mutation testing\n\n- deselected tests/test_a.py::test_x\n" in text
    monkeypatch.setattr(cli, "MAKE_SANDBOX", sandbox_factory())
    assert main(["run", str(root)]) == 0
    assert "Left out" not in (root / ".gauntlet" / "EVIDENCE.md").read_text()


def test_pin_keeps_everything_else_in_the_policy(root: Path, write_policy: WritePolicy) -> None:
    pol = write_policy("crap_ceiling = 6\nmax_unmutated = 2\nrequire_arch = true\n")
    assert main(["pin", str(root), "--policy", str(pol)]) == 0
    kept = cli.policy.load(pol)
    assert (kept.crap_ceiling, kept.max_unmutated, kept.require_arch) == (6, 2, True)
    assert str(root.resolve() / "gauntlet.toml") in kept.pins


def test_the_help_says_what_each_command_and_option_is_for(capsys: Out) -> None:
    for argv in (["--help"], ["run", "--help"], ["pin", "--help"]):
        with pytest.raises(SystemExit):
            main(argv)
    out = " ".join(capsys.readouterr().out.split())
    for text in (
        "pin record the reviewed gauntlet.toml in the policy",
        "run run the tests and mutation testing, and judge the results",
        "root the git checkout (default: here)",
        "--policy FILE policy file (default: ~/.config/gauntlet/policy.toml)",
        "--only PATH[:LO-HI] limit to a file, directory/ or line range",
        "--changed [REF] limit to the lines that differ from REF (default HEAD: your uncommitted work)",
        "--sandbox {local,openshell} where project code runs (default: the policy's, else local)",
    ):
        assert text in out, text


def test_the_notices_and_reports_are_exact(root: Path, capsys: Out) -> None:
    (root / "gauntlet.toml").unlink()
    assert main(["run", str(root)]) == 0
    err = capsys.readouterr().err
    assert err.startswith(
        "gauntlet: mutating the code under '.'\n"
        'note: project code runs on this machine; for isolation set sandbox = "openshell" in the policy '
        "or pass --sandbox openshell\n"
    )
    assert (
        "- gauntlet.toml sha256: `none (no gauntlet.toml: defaults)`"
        in (root / ".gauntlet" / "EVIDENCE.md").read_text()
    )
