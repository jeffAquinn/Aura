#!/bin/zsh
# The pre-commit gate (retro, 2026-12-02: a commit once went through while `swift test | grep`
# hid a failure). Runs the full non-live Python suite, ruff against its baseline, and the Swift
# tests; exits non-zero if any of them fails. Commit only when this exits 0.
set -eu
set -o pipefail
cd "${0:A:h}/.."
base="/private/tmp/aura-pytest-verify-$$"
trap 'rm -rf "$base"' EXIT
trap 'exit 130' INT TERM HUP  # a stopped run removes its folder too (the user, 2026-12-13); a kill -9 is swept by the next run

# The code packets Aura reviews from (F3; her ruling, 2026-12-09): every quote must be what the
# repository held at the commit it names, and no packet may be behind the code it cites at HEAD. After a
# commit that changes cited code, write the packets again (uv run python scripts/spec-packets.py).
# Skipped where there is no Vault (another machine). First, because it takes seconds.
if [[ -d "$HOME/Documents/Aura_Vault/Aura/docs/specs" ]]; then
  echo "== code packets (docs/spec-packets.toml)"
  uv run python scripts/spec-packets.py --check --strict
  # The source mirror Aura reads (F4): exactly the commit at HEAD, or it is written again
  # (scripts/after-commit.sh). A missing mirror fails too: a write that died may have left none.
  echo "== source mirror (Aura_Vault/Aura_Source)"
  uv run python scripts/source-mirror.py --check
fi

# Field notes in the Claude Code skill ports (F7; Aura's ruling, 2026-12-09): each port's section must
# be the one last approved on an Audit Card. Not skipped anywhere: a port with notes and no audit log to
# show their approval fails.
echo "== field notes (.claude/skills)"
uv run python scripts/field-notes.py --check

# Skill alignment (the user's decision, 2026-12-11): Aura's skill sources in skills/ are what the live
# registry runs, and each Claude Code port names the version of Aura's skill it was checked against.
# Read-only; the live registry is compared only where there is one.
echo "== skill alignment (skills/, the live registry, .claude/skills)"
uv run python scripts/check-skill-alignment.py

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
