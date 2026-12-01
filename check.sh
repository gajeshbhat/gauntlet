#!/usr/bin/env bash
# One-line quality gate: lint, format, types, tests (100% branch coverage), then gauntlet on itself incl. mutation.
set -euo pipefail
cd "$(dirname "$0")"
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest -q --cov-report=json
./scripts/mutate.sh
uv run gauntlet stamp . --artifacts .
uv run gauntlet check . --artifacts . --policy policy.ci.toml
uv run gauntlet harden . --artifacts . --policy policy.ci.toml
