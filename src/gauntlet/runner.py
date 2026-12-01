"""Produce the reports the checks judge: fixed, pinned commands run in a sandbox on a private snapshot of the repo.

Nothing the repository contains chooses what runs: commands, tool versions and output names are defined here.
Target code (its tests, mutation runs) executes in the sandbox (this machine unless the policy says otherwise), on the
snapshot; its outputs are read from the snapshot.
"""

import posixpath
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from gauntlet.config import Config
from gauntlet.errors import GauntletError
from gauntlet.provenance import is_test, source_files
from gauntlet.safefs import MAX_ARTIFACT_BYTES
from gauntlet.sandbox import ExecResult, Sandbox
from gauntlet.scope import EVERYTHING, Scope
from gauntlet.snapshot import snapshot
from gauntlet.steps import ARTIFACTS, COVERAGE_RC, DESELECTED, LEFT_OUT, MUTATION, OWNED_COVERAGE, Step
from gauntlet.steps import steps as fixed_steps

OUT_DIR = ".gauntlet-out"
MUTANTS = "mutants"  # where mutmut works, and caches verdicts it would reuse
PATH_OK = re.compile(r"^(\.|[A-Za-z0-9_][A-Za-z0-9_./-]*)$")


def _safe_path(value: str) -> str:
    if not PATH_OK.match(value) or ".." in value.split("/"):
        raise GauntletError(f"unsafe path {value!r}")
    return value


def steps(cfg: Config, project_dir: str, files: tuple[str, ...]) -> list[Step]:
    out = f"{project_dir}/{OUT_DIR}"
    return fixed_steps(posixpath.normpath(_safe_path(cfg.src)), project_dir, out, files)


def checkable(source: Path, scope: Scope) -> list[str]:
    """The source files in scope, outside the tests."""
    names = [f for f in source_files(source) if not is_test(f)]
    found = scope.files(names) if scope.entries else names
    if not found:
        raise GauntletError("nothing to check: the scope touches no source file outside the tests")
    return found


def to_mutate(source: Path, cfg: Config, scope: Scope) -> tuple[str, ...]:
    """The files the mutation step mutates: those in scope, outside the tests, under src. Never none.

    A scope that leaves none has nothing to prove, and says so before any test runs."""
    src = posixpath.normpath(_safe_path(cfg.src))
    found = tuple(f for f in checkable(source, scope) if src == "." or f.startswith(f"{src}/"))
    if not found:
        raise GauntletError(f"nothing to mutate: no source file in scope is under src ({src!r})")
    return found


def output_tail(done: ExecResult) -> str:
    """The end of what a failed command printed: stderr and stdout, whichever have content."""
    return " | ".join(part for part in (done.stderr.strip(), done.stdout.strip()) if part)[-2000:]


def _stale(box: Sandbox, files: tuple[str, ...]) -> tuple[str, ...]:
    """The report, and everything mutmut would take for its own cache: it copies the project into its directory."""
    cached = (MUTANTS, "mutmut-stats.json", *(f"{f}.meta" for f in files))
    return tuple(f"{box.project_dir}/{name}" for name in (f"{OUT_DIR}/{MUTATION}", *cached))


def _clear(box: Sandbox, stale: tuple[str, ...]) -> None:
    removal = box.exec(["rm", "-rf", "--", *stale], {}, 60)
    if removal.code != 0:
        raise GauntletError(f"could not clear the old mutation report: {output_tail(removal)}")


def _run_step(box: Sandbox, step: Step) -> ExecResult:
    print(f"gauntlet: {step.name} (up to {step.timeout // 60} min)", file=sys.stderr, flush=True)
    done = box.exec(step.argv, dict(step.env), step.timeout)
    if done.code != 0 and step.must_pass:
        raise GauntletError(f"step {step.name!r} failed (exit {done.code}): {output_tail(done)}")
    return done


def _left_out(done: ExecResult) -> bytes:
    """The tests a step says it ran without."""
    lines = [line for line in done.stderr.splitlines() if line.startswith(DESELECTED)]
    for line in lines:
        print(f"gauntlet: mutation ran without tests that fail under mutmut: {line}", file=sys.stderr)
    return "".join(f"{line}\n" for line in lines).encode()


def _run_steps(box: Sandbox, plan: list[Step], stale: tuple[str, ...]) -> dict[str, bytes]:
    """Run the plan. `stale` (the mutation report, and mutmut's working directory with its cached verdicts) is removed
    by the sandbox itself right before the mutation step: a file the tests left behind can never stand in for the report
    of a mutation run that crashed or timed out, and the host never touches a path the tests could have turned into a
    symlink."""
    captured = {LEFT_OUT: b""}
    for step in plan:
        if step.name == "mutation":
            _clear(box, stale)
        done = _run_step(box, step)
        captured[LEFT_OUT] += _left_out(done)
        if step.capture and done.stdout:
            captured[step.capture] = done.stdout.encode()
            _check_size(step.capture, captured[step.capture])
    return captured


def _check_size(name: str, data: bytes) -> None:
    if len(data) > MAX_ARTIFACT_BYTES:
        raise GauntletError(f"{name} is {len(data)} bytes, over the {MAX_ARTIFACT_BYTES} byte limit")


def _read_artifact(path: Path) -> bytes | None:
    if path.is_symlink():
        raise GauntletError(f"{path.name} is a symlink")
    data = path.read_bytes() if path.is_file() else None
    if data is not None:
        _check_size(path.name, data)
    return data


def _written(snap: Path, names: list[str]) -> dict[str, bytes]:
    """The artifacts the sandbox wrote to its output directory."""
    if (snap / OUT_DIR).is_symlink():  # the tests swapped the output directory for a link to somewhere on the host
        raise GauntletError(f"{OUT_DIR} is a symlink")
    found = {name: _read_artifact(snap / OUT_DIR / name) for name in names}
    return {name: data for name, data in found.items() if data is not None}


def _collect(snap: Path, plan: list[Step], captured: dict[str, bytes]) -> dict[str, bytes]:
    """The artifacts: a step's captured stdout, else the file the sandbox wrote. A file never stands in for a
    captured artifact, so the tests cannot forge one by leaving it in the output directory."""
    stdout = {step.capture for step in plan}
    found = {**_written(snap, [n for n in ARTIFACTS if n not in stdout]), **captured}
    missing = [n for n in ARTIFACTS if n not in found]
    if missing:
        raise GauntletError(f"the sandbox did not produce {', '.join(missing)}")
    return found


def produce(
    source: Path, cfg: Config, make_sandbox: Callable[[Path], Sandbox], scope: Scope = EVERYTHING
) -> dict[str, bytes]:
    """Run the pipeline in a sandbox and return the reports it produced, by name."""
    files = to_mutate(source, cfg, scope)
    with tempfile.TemporaryDirectory(prefix="gauntlet-") as tmp:
        snap = Path(tmp) / "project"
        snapshot(source, snap)
        (snap / OUT_DIR).mkdir()
        (snap / OUT_DIR / COVERAGE_RC).write_text(OWNED_COVERAGE)
        box = make_sandbox(snap)
        plan = steps(cfg, box.project_dir, files)
        try:
            box.ensure()
            captured = _run_steps(box, plan, _stale(box, files))
            box.fetch(OUT_DIR)
        finally:
            box.remove()
        return _collect(snap, plan, captured)
