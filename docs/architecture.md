# Architecture

```mermaid
flowchart LR
    A["produce<br/>tests + mutation testing<br/>on a private copy"] --> B["judge<br/>the checks read the reports<br/>and the source"] --> C["confirm<br/>the source did not change,<br/>then print and write"]
```

It all happens in one process (`cli._run`). No report is read from an earlier run or from anywhere else.

1. **Produce** (`runner.py`): copy the files git lists into a private temp dir (`snapshot.py`) and add gauntlet's own
   coverage configuration. Then run the pinned commands in `steps.py` in a sandbox and read back their two reports.
2. **Judge:** each check takes the reports and the source, and returns a `GateResult`. None of them runs project code.
3. **Confirm:** if HEAD or any listed file changed since the start (`provenance.fingerprint`), the run exits `2`.
   Otherwise, print the results and write `.gauntlet/` (`output.py`).

## Modules

| Module | Job |
|---|---|
| `cli.py` | the two commands; puts everything together |
| `steps.py` | pinned tools, and the mutmut and coverage.py settings gauntlet uses instead of the repo's |
| `crap.py`, `units.py` | CRAP score per function; `units.py` finds functions with Python's parser, so comments can't hide them |
| `mutation.py` | the mutation score, where each mutant is, and the branching functions that have none |
| `exclusions.py` | `# pragma: no mutate` comments, matched the way mutmut matches them |
| `arch.py`, `layers.py` | layer check; grimp runs in a separate, isolated process and never imports project code |
| `policy.py`, `config.py` | your limits, and the repo's, which can only be stricter |
| `changed.py`, `scope.py` | `--changed` and `--only` |
| `safefs.py` | reads source the way Python does (UTF-8 only), size-limited and only inside the project |
| `sandbox.py`, `openshell.py` | where project code runs |

`gauntlet.toml` sets the import order of these modules, and gauntlet checks it on itself.

## The mutmut override

mutmut has no option to ignore the repo's settings. `OWNED_MUTMUT` in `steps.py` replaces its private `_config_reader`
and gives it the exact list of files to mutate. If that function is missing, the run stops. Before updating the mutmut pin:

- Read the new version's `configuration.py`, `pragma_handling.py` and the rules for code it skips in `file_mutation.py`.
- Update `exclusions.py` and `units.is_mutable` to match.
- Run `tests/test_bypasses.py`.

Dependabot doesn't see the pins in `steps.py`; update them by hand.

## Adding a check

Write its logic in a module, add a function in `cli.py` that returns a `GateResult`, and call it from `_judge`. It must
raise `GauntletError` if it checked nothing. Add a case to `tests/test_bypasses.py` for anything that could fool it.
