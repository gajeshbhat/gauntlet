"""EVIDENCE.md: what ran, against exactly which source, under which rules, and what it cannot show."""

from collections.abc import Sequence
from importlib.metadata import version

from gauntlet.policy import Policy
from gauntlet.results import GateResult

LIMITS = (
    "- The gates measure the code against the configured constraints; they cannot show those constraints are complete.",
    "- Tests can forge coverage or mutation results; a sandbox protects the host, not the numbers.",
    "- Mutation testing samples the mutants its tool generates; a surviving or missing mutant is no proof either way.",
    "- A human should review the code and its tests, not only this report.",
)


def _row(r: GateResult) -> str:
    verdict = ("SKIPPED" if r.skipped else "PASS") if r.ok else "FAIL"
    return f"| {r.gate} | {verdict} | {r.summary.replace('|', chr(92) + '|')} |"


def _section(title: str, items: Sequence[str]) -> list[str]:
    return ["", title, "", *[f"- {item}" for item in items]] if items else []


def render(
    results: Sequence[GateResult],
    *,
    scope: str,
    fingerprint: str,
    config_sha256: str,
    policy: Policy,
    created: str,
    command: str,
    left_out: Sequence[str] = (),
) -> str:
    overall = "PASS" if all(r.ok for r in results) else "FAIL"
    lines = [
        "# Evidence report",
        "",
        f"Generated {created} by gauntlet {version('gauntlet')}.",
        "",
        f"- Scope: {scope}",
        f"- Source fingerprint: `{fingerprint}`",
        f"- gauntlet.toml sha256: `{config_sha256}`",
        f"- Policy: crap ceiling {policy.crap_ceiling}, mutation floor {policy.mutation_floor}, "
        f"exclusion budget {policy.max_exclusions}, unmutated budget {policy.max_unmutated}",
        "",
        "## Gates",
        "",
        "| Gate | Result | Summary |",
        "|---|---|---|",
        *[_row(r) for r in results],
        "",
        f"**Overall: {overall}**",
    ]
    for r in results:
        lines += _section(f"### {r.gate}", [f"`{f}`" for f in r.findings])
    lines += _section("## Left out of mutation testing", left_out)
    lines += ["", "## What this does not prove", "", *LIMITS, "", "## Reproduce", "", "```", command, "```", ""]
    return "\n".join(lines)
