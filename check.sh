#!/usr/bin/env bash
# One-line quality gate: lint, format, types, tests (100% branch coverage), then gauntlet on itself.
set -euo pipefail
cd "$(dirname "$0")"
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest -q
uv run gauntlet run . --policy policy.ci.toml
