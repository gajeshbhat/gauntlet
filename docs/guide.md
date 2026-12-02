# Guide

## Commands

| Command | What it does |
|---|---|
| `gauntlet run [ROOT]` | Runs the tests and mutation testing on a private copy, and judges the results. |
| `gauntlet pin [ROOT]` | Records the hash of the `gauntlet.toml` you reviewed in your policy. Any later change exits `2`. |

| Option | Meaning |
|---|---|
| `--policy FILE` | Policy file (default `~/.config/gauntlet/policy.toml`). Works with both commands; the rest are for `run`. |
| `--changed [REF]` | Only check functions with lines that differ from `REF` (default `HEAD`: uncommitted work). |
| `--only PATH[:LO-HI]` | Only check a file, `DIR/` or line range. Repeatable; adds to `--changed`. |
| `--sandbox local\|openshell` | Where project code runs (default: the policy's choice, else `local`). |

With a scope, the tests still run in full, and whole functions are checked, not single lines. A scope needs at least
one function and one mutant, or the run exits `2`. Finish with a full run.

## Fix a failure

- **CRAP too high:** test the function's branches, or split it. Above complexity 8, only splitting it helps.
- **`survived [old -> new]`:** no test fails when `old` becomes `new`. Add the assertion that does.
- **`suspicious`:** the tests for this code failed without a planted bug. Each set of tests must pass on its own, and
  while another copy of it runs. Look for tests that depend on others, or share a file, port or folder.
- **`no mutants`:** mutmut skips most decorated functions (all but a lone `@staticmethod` or `@classmethod`), code under
  a module-level `if`, methods of nested classes, lambdas outside functions, functions that share a name,
  some special methods (such as `__new__`, or an enum's `__init__`),
  and code outside `src`. Move the logic into a plain function under `src`. A plain function can have none either, if
  mutmut finds nothing to change (a loop that only calls a method, say). Review it, then allow it with `max_unmutated`.
- **`no mutants` in a test:** move the tests to a top-level `tests/` folder.
- **`SyntaxError` in code that works:** gauntlet's Python may be older than the project's. Reinstall it with
  `uv tool install --python <version>` and the URL in the README.

## Configure a project (optional)

`gauntlet.toml`, in the project root. Unknown keys are errors.

```toml
src = "src"      # code to mutate; default: src/, else the only top-level package, else the root

[crap]
max = 6          # may only be stricter than the policy

[mutation]
min_score = 95   # may only be stricter than the policy

[layers]         # outermost first; imports may only point down this list
order = ["app.web", "app.service", "app.domain"]
```

Each layer is a package or a module. All of the project's code except its tests is read, so a helper can't hide an import.

## Set your own limits

Copy [`examples/policy.toml`](../examples/policy.toml), which lists every key and its default, to
`~/.config/gauntlet/policy.toml`. Keep it where the agent can't edit it. To lock a repo's config, run `gauntlet pin .`.

Two settings apply to every repo that uses the policy. With `require_pin = true`, a repo without a pinned
`gauntlet.toml` exits `2`, so create one before pinning it. With `require_arch = true`, a repo without layers fails.

## Use it in CI

```sh
gauntlet run . --policy /etc/gauntlet/policy.toml
```

Keep the policy and the workflow where a pull request can't change them. Run the whole project, or use `--changed` with
the full ID of a base commit you trust, in a checkout the agent can't write to. The default, `HEAD`, leaves out work
that is already committed. Upload `.gauntlet/EVIDENCE.md` and
`.gauntlet/results.json` if you want to keep them.

## Isolate project code

By default, project code runs as you, in a copy of the repo, with fewer environment variables but no isolation. To
isolate it, start an [OpenShell](https://github.com/NVIDIA/OpenShell) gateway, then:

```sh
uv tool install "gauntlet[openshell] @ git+https://github.com/gajeshbhat/gauntlet@v0.3.0"
gauntlet run . --sandbox openshell   # or: sandbox = "openshell" in your policy
```

The sandbox can't see your files, and its only network access is the Python package index. It protects your machine, not the results.

## Upgrade from v0.2

1. `uv tool uninstall gauntlet-core`, then install v0.3 as in the [README](../README.md#use-it).
2. In your policy, remove `allow_unstamped` and `allow_config_excludes`, even if they are `false`. `max_exclusions` now
   defaults to 0 and only counts `# pragma: no mutate`. If your policy sets a value (`gauntlet pin` used to write 10),
   it still applies: review it. `max_unmutated` is new and defaults to 0.
3. In `gauntlet.toml`, remove `[mutation] tool`, `layers.roots` and `layers.forbid`. Use full import names for layers:
   with `src = "src/app"`, `web` becomes `app.web`. All layers must be under one source folder; if yours aren't, move
   them or remove `[layers]`. If `src` isn't set, its default is no longer always `.` (see above).
   `language = "python"` still works but isn't needed. If you use pins, run `gauntlet pin .` again.
4. Replace `check`, `stamp`, `init`, `spec`, `diagram` and the single-check commands with `gauntlet run`. Reports are
   always written to `.gauntlet/`, so remove `--artifacts`, `--source`, `--out`, `--json`, `--report` and `--feature`.
5. Expect new failures: repo coverage exclusions and `pragma: no cover` no longer count, indirect imports do, source
   must be UTF-8, and some complexity scores changed. There is no Cosmic Ray and no language plugins.
6. If you use the Claude Code plugin, update it, then restart Claude Code. The old skill uses commands that no longer
   exist:

   ```sh
   claude plugin marketplace update gauntlet
   claude plugin update gauntlet@gauntlet
   ```

To run tests and checks in separate CI jobs, or use your own toolchain, stay on v0.2. Its saved-result checks can be
fooled, so don't rely on them as a security control.
