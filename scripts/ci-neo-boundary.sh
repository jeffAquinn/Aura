#!/bin/sh
# NEO-006/007/008/009: run Neo contracts without allowing silent skips.
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
RESULT_DIR="${NEO_CI_RESULTS_DIR:-$ROOT/.build/ci}"
RESULT_FILE="$RESULT_DIR/neo-boundary.junit.xml"
mkdir -p "$RESULT_DIR"

cd "$ROOT"
uv run pytest -q --strict-config --strict-markers \
  tests/test_meta_roles.py tests/test_ci_gate.py tests/test_role_parity.py \
  tests/test_persona_schema_lock.py \
  tests/test_verification_report.py \
  --junitxml="$RESULT_FILE"
uv run python scripts/check-junit-no-skips.py "$RESULT_FILE"
