#!/bin/zsh
# The pre-commit gate (retro, 2026-12-02: a commit once went through while `swift test | grep`
# hid a failure). Runs the full non-live Python suite, ruff against its baseline, and the Swift
# tests; exits non-zero if any of them fails. Commit only when this exits 0.
set -eu
set -o pipefail
cd "${0:A:h}/.."
base="/private/tmp/aura-pytest-verify-$$"
trap 'rm -rf "$base"' EXIT

# The code packets Aura reviews from (F3; her ruling, 2026-12-09): every quote must be what the
# repository held at the commit it names, and no packet may be behind the code it cites at HEAD. After a
# commit that changes cited code, write the packets again (uv run python scripts/spec-packets.py).
# Skipped where there is no Vault (another machine). First, because it takes a second.
if [[ -d "$HOME/Documents/Aura_Vault/Aura/docs/specs" ]]; then
  echo "== code packets (docs/spec-packets.toml)"
  uv run python scripts/spec-packets.py --check --strict
fi

echo "== pytest (non-live)"
uv run pytest -q tests -m "not live" --basetemp "$base" -p no:cacheprovider

echo "== ruff (baseline: scripts/ruff-baseline.txt)"
baseline=$(<scripts/ruff-baseline.txt)
count=$(uv run ruff check --output-format concise --quiet | grep -c ':[0-9]*:[0-9]*:' || true)
if (( count > baseline )); then
  echo "ruff: $count errors, baseline $baseline. Fix the new ones: uv run ruff check" >&2
  exit 1
fi
echo "ruff: $count errors (baseline $baseline)"

echo "== swift test"
(cd app && swift test)
echo "verify: all checks passed"
