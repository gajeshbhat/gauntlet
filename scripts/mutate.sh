#!/usr/bin/env bash
# Mutation-test gauntlet and write ./mutmut-results.txt for `gauntlet harden`.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf mutants
run=(uv run --with mutmut==3.8.1 mutmut)
PYTEST_ADDOPTS=--no-cov "${run[@]}" run > /dev/null || true # survivors make mutmut exit non-zero; `harden` judges the score
"${run[@]}" results --all true > mutmut-results.txt
rm -rf mutants
