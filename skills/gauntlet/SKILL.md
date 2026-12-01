---
name: gauntlet
description: Find out whether a Python project's tests really check its code, using CRAP scores, mutation testing and optional layer rules. Use when the user says "gauntlet", "are these tests any good", or "run the quality gates".
argument-hint: "[run] [path]"
---
Work from the root of the git repository. Never edit the policy (`~/.config/gauntlet/policy.toml`), run `gauntlet pin`,
or loosen `gauntlet.toml` to make a check pass. Those are the user's decisions.

## Setup
1. If `gauntlet --version` isn't 0.3 or later, run `uv tool uninstall gauntlet-core` (if installed), then
   `uv tool install git+https://github.com/gajeshbhat/gauntlet@v0.3.0`. Never use `uvx gauntlet`: it's another project.
2. `run` executes the project's tests on this machine, in a copy that is not isolated. Don't run code the user doesn't
   trust without `--sandbox openshell`, which needs the `openshell` extra and a gateway.

## Use
- While working, use `gauntlet run . --changed` (uncommitted work) or `--changed main` (the whole branch). Finish with
  a full `gauntlet run .`. No config is needed.
- Exit codes: 0 passed; 1 a check failed; 2 gauntlet could not check, which is never a pass (read the message).
- `CRAP`: test the branches, or split the function.
- `survived [old -> new]`: no test fails when `old` becomes `new`. Add the assertion that does.
- `suspicious`: these tests fail even without a planted bug. Make them pass on their own and in parallel.
- `no mutants`: mutmut can't change that code (it's decorated, for example). Move its logic into a plain function that
  the tests check. If it's already a plain function, or that isn't practical, ask the user about `max_unmutated`. If
  it's a test, move the tests to a top-level `tests/` folder.
- Fix the cause. Never add `# pragma: no mutate`, delete or skip tests, or change how the tests run to raise a score.
- Show gauntlet's output as is, along with what `.gauntlet/EVIDENCE.md` says was skipped or not proven. A pass doesn't
  replace code review.
