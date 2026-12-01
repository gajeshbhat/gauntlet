import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from gauntlet import arch, changed, crap, exclusions, mutation, output, policy, report, runner
from gauntlet.config import Config, load
from gauntlet.errors import GauntletError
from gauntlet.openshell import OpenShellSandbox
from gauntlet.policy import SANDBOXES, Policy
from gauntlet.provenance import fingerprint
from gauntlet.results import GateResult
from gauntlet.sandbox import LocalSandbox, Sandbox
from gauntlet.scope import Scope, parse
from gauntlet.steps import COVERAGE, IMAGE, LEFT_OUT, MUTATION


@dataclass(frozen=True)
class Run:
    root: Path  # the git checkout, with gauntlet.toml if there is one
    cfg: Config  # effective config: the repo's values after the policy has been applied
    scope: Scope
    policy: Policy


def _arch(run: Run) -> GateResult:
    cfg = run.cfg
    if not cfg.layers:
        return GateResult("arch", not run.policy.require_arch, "arch: skipped (no layers configured)", skipped=True)
    result = arch.check(run.root, cfg.src, cfg.layers)
    found = tuple(result.violations)
    summary = f"arch: {result.modules} module(s) checked, {len(found)} violation(s)"
    return GateResult("arch", not found, summary, found, {"modules": result.modules, "violations": len(found)})


def _crap(run: Run, text: str) -> GateResult:
    result = crap.check(run.root, crap.read_coverage(text), run.cfg.crap_max, run.scope)
    if result.evaluated == 0:
        raise GauntletError("no functions were evaluated: the scope touches none")
    found = tuple(
        f"{path}:{f.line}: {f.name} CRAP {f.crap:.1f} > {run.cfg.crap_max} "
        f"(complexity {f.complexity}, coverage {f.coverage:.0%})"
        for path, f in result.offenders
    )
    summary = f"crap: {result.evaluated} function(s) checked, {len(found)} over CRAP {run.cfg.crap_max}"
    return GateResult("crap", not found, summary, found, {"functions": result.evaluated, "over": len(found)})


def _places(run: Run) -> dict[str, mutation.Where]:
    return mutation.places(run.root, runner.to_mutate(run.root, run.cfg, run.scope))


def _unmutated(run: Run, text: str) -> GateResult:
    found = mutation.unmutated(text, _places(run), run.root, runner.checkable(run.root, run.scope), run.scope)
    budget = run.policy.max_unmutated
    summary = f"unmutated: {len(found)} branching function(s) without mutants (budget {budget})"
    return GateResult("unmutated", len(found) <= budget, summary, tuple(found), {"functions": len(found)})


def _mutation(run: Run, text: str) -> GateResult:
    m = mutation.check(text, _places(run), run.scope)
    ok = m.pct >= run.cfg.mutation_min
    summary = f"mutation score {m.pct:.1f}% {'>=' if ok else '<'} {run.cfg.mutation_min}%"
    stats = {"score": m.pct, "caught": m.caught, "total": m.total}
    return GateResult("mutation", ok, summary, tuple(m.survivors), stats)


def _exclusions(run: Run) -> GateResult:
    single, regions = exclusions.pragmas(run.root, run.scope)
    ok = len(single) <= run.policy.max_exclusions and not regions
    summary = (
        f"exclusions: {len(single)} `no mutate` comment(s) (budget {run.policy.max_exclusions}), "
        f"{len(regions)} block or start/end (never allowed)"
    )
    return GateResult("exclusions", ok, summary, (*single, *regions), {"single": len(single), "regions": len(regions)})


def _judge(run: Run, produced: Mapping[str, bytes]) -> list[GateResult]:
    return [
        _arch(run),
        _crap(run, produced[COVERAGE].decode()),
        _exclusions(run),
        _mutation(run, produced[MUTATION].decode()),
        _unmutated(run, produced[MUTATION].decode()),
    ]


def gate_sandbox(project: Path, pol: Policy) -> Sandbox:
    """Where project code runs."""
    return OpenShellSandbox(project, IMAGE) if pol.sandbox == "openshell" else LocalSandbox(project)


MAKE_SANDBOX: Callable[[Path, Policy], Sandbox] = gate_sandbox


def _parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("root", nargs="?", type=Path, default=Path("."), help="the git checkout (default: here)")
    shared.add_argument(
        "--policy", type=Path, metavar="FILE", help="policy file (default: ~/.config/gauntlet/policy.toml)"
    )
    parser = argparse.ArgumentParser(prog="gauntlet")
    parser.add_argument("--version", action="version", version=f"gauntlet {version('gauntlet')}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pin", parents=[shared], help="record the reviewed gauntlet.toml in the policy")
    run = commands.add_parser("run", parents=[shared], help="run the tests and mutation testing, and judge the results")
    run.add_argument(
        "--only", action="append", default=[], metavar="PATH[:LO-HI]", help="limit to a file, directory/ or line range"
    )
    run.add_argument(
        "--changed",
        nargs="?",
        const="HEAD",
        metavar="REF",
        help="limit to the lines that differ from REF (default HEAD: your uncommitted work)",
    )
    run.add_argument("--sandbox", choices=SANDBOXES, help="where project code runs (default: the policy's, else local)")
    return parser


def _scope(args: argparse.Namespace) -> Scope:
    """`--only` and `--changed` add up: the code they name is all that the checks look at."""
    picked = parse(args.only)
    if args.changed is None:
        return picked
    found = changed.entries(args.root, args.changed)
    if not found:
        raise GauntletError(f"nothing to check: no source file differs from {args.changed}")
    return Scope((*picked.entries, *found))


def _build(args: argparse.Namespace) -> Run:
    pol = policy.load(args.policy)
    path = args.root / "gauntlet.toml"
    policy.check_pin(pol, path)
    cfg = policy.apply(load(path), pol)
    return Run(args.root, cfg, _scope(args), replace(pol, sandbox=args.sandbox or pol.sandbox))


def _announce(run: Run) -> None:
    print(f"gauntlet: mutating the code under {run.cfg.src!r}", file=sys.stderr)
    if run.policy.sandbox == "local":
        print(
            'note: project code runs on this machine; for isolation set sandbox = "openshell" in the policy '
            "or pass --sandbox openshell",
            file=sys.stderr,
        )


def _config_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "none (no gauntlet.toml: defaults)"


def _evidence(run: Run, args: argparse.Namespace, results: list[GateResult], source: str, left_out: str) -> str:
    only = [f"--only {item}" for item in args.only]
    since = [f"--changed {args.changed}"] if args.changed else []
    return report.render(
        results,
        scope=str(run.scope),
        fingerprint=source,
        config_sha256=_config_hash(run.root / "gauntlet.toml"),
        policy=run.policy,
        created=datetime.now(UTC).isoformat(timespec="seconds"),
        command=" ".join([f"gauntlet run {args.root}", *only, *since]),
        left_out=left_out.splitlines(),
    )


def _print(results: list[GateResult]) -> None:
    for r in results:
        for line in r.findings:
            print(line)
        print(r.summary)


def _run(args: argparse.Namespace) -> int:
    output.clear(args.root)  # a run that stops early must not leave an older run's report to be mistaken for its own
    before = fingerprint(args.root)
    run = _build(args)
    crap.parse_all(run.root)  # now, not after an hour of mutation testing
    _announce(run)
    produced = runner.produce(run.root, run.cfg, lambda project: MAKE_SANDBOX(project, run.policy), run.scope)
    results = _judge(run, produced)
    evidence = _evidence(run, args, results, before, produced[LEFT_OUT].decode())
    if fingerprint(args.root) != before:  # after everything that read the source, the checks included
        raise GauntletError("source changed while the gauntlet ran; rerun it")
    _print(results)
    as_json = json.dumps([asdict(r) for r in results], indent=2) + "\n"
    folder = output.write(args.root, {**produced, output.EVIDENCE: evidence.encode(), output.RESULTS: as_json.encode()})
    print(f"evidence: {folder / output.EVIDENCE}")
    return 0 if all(r.ok for r in results) else 1


def _pin(args: argparse.Namespace) -> int:
    target = args.policy or policy.default_path()
    path = args.root / "gauntlet.toml"
    load(path)
    policy.pin(policy.load(args.policy, missing_ok=True), path, target)
    print(f"pinned {path} in {target}")
    return 0


def _dispatch(args: argparse.Namespace) -> int:
    return _run(args) if args.command == "run" else _pin(args)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _dispatch(args)
    except (OSError, GauntletError) as e:
        print(f"gauntlet: {e}", file=sys.stderr)
    except KeyError as e:  # a report without a field its reader needs
        print(f"gauntlet: malformed input, missing {e}", file=sys.stderr)
    except (ValueError, TypeError) as e:  # a report the reader cannot parse (json.JSONDecodeError is a ValueError)
        print(f"gauntlet: malformed input: {e}", file=sys.stderr)
    except Exception as e:  # never exit 1 for it: that says a check failed
        print(f"gauntlet: unexpected {type(e).__name__}: {e}", file=sys.stderr)
    return 2
