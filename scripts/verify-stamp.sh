#!/bin/zsh
# A record that scripts/verify.sh passed on one exact commit. The pre-push hook (scripts/pre-push.sh)
# lets a push to main through only for a commit that has one (the user, 2026-12-15: four times a
# commit was pushed after verify had failed, each time with a rule against it in Claude Code's notes).
# A stamp is written only from a working tree that holds exactly that commit, so it vouches for the
# commit and nothing else: verify in this shared tree, with another agent's changes in it, writes none.
#
#   verify-stamp.sh clean        exit 0 if the working tree holds exactly HEAD (no change, no new file)
#   verify-stamp.sh write <sha>  write the stamp for <sha>; refused unless HEAD is <sha> and the tree is clean
#   verify-stamp.sh check <sha>  exit 0 if <sha> has a stamp
#
# Stamps live outside any clone, so a verify run in a clean clone vouches for the push made from here:
# AURA_VERIFY_STAMPS, or ~/Library/Caches/aura-verify. One small file per commit, named by its hash.
set -eu
stamps="${AURA_VERIFY_STAMPS:-$HOME/Library/Caches/aura-verify}"

clean() {
  local changes
  changes="$(git status --porcelain --untracked-files=all)" || return 1  # a git that fails proves nothing
  [[ -z "$changes" ]]
}

full_sha() {
  [[ "$1" =~ '^[0-9a-f]{40}$' ]] || { echo "verify-stamp: not a full commit hash: $1" >&2; return 2 }
}

case "${1:-}" in
  clean)
    clean
    ;;
  write)
    full_sha "${2:-}"
    if [[ "$(git rev-parse HEAD)" != "$2" ]]; then
      echo "verify-stamp: HEAD is not $2: no stamp" >&2
      exit 1
    fi
    if ! clean; then
      echo "verify-stamp: the working tree differs from $2: no stamp" >&2
      exit 1
    fi
    mkdir -p "$stamps"
    print -r -- "verify: all checks passed on $2 at $(date '+%Y-%m-%d %H:%M:%S %z') in ${PWD}" > "$stamps/$2"
    ;;
  check)
    full_sha "${2:-}"
    [[ -f "$stamps/$2" ]]
    ;;
  *)
    echo "usage: verify-stamp.sh clean | write <sha> | check <sha>" >&2
    exit 2
    ;;
esac
