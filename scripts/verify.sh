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
# The commit this run vouches for, and whether the tree held exactly it when the run began: only then
# does a pass write the stamp the pre-push hook asks for (scripts/verify-stamp.sh, the user, 2026-12-15).
# A stamp comes only from the private clone ship-from-clone.sh makes (AURA_SHIP_CLONE names it): no one
# else edits that tree while the tests run, as they can in the shared one (code review, 2026-12-15).
head="$(git rev-parse HEAD 2>/dev/null || true)"
clean_at_start=0
if [[ -n "$head" && "${AURA_SHIP_CLONE:-}" == "$(pwd -P)" ]]; then
  scripts/verify-stamp.sh clean 2>/dev/null && clean_at_start=1
fi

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
  # The best-practices shelf (ticket T2a, 2026-12-16): its imported files are still what came from their
  # pinned commits, by a record kept in git. Offline; a refresh also runs it with --fetch.
  echo "== best-practices shelf (docs/shelf-sources.toml)"
  uv run python scripts/shelf-integrity.py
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

echo "== agency (offline simulations and saved reports)"
uv run python -B research/agency/acceptance_v2.py all
uv run python -B -m unittest discover -s research/agency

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
# A stamp only if the tree held exactly HEAD from start to end; its absence fails nothing here, it only
# keeps this commit from being pushed to main.
if (( clean_at_start )) && scripts/verify-stamp.sh write "$head"; then
  echo "verify: push stamp written for ${head:0:7}"
else
  echo "verify: no push stamp (only a clean ship-from-clone.sh clone gets one). Ship with scripts/ship-from-clone.sh"
fi
