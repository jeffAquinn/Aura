#!/bin/zsh
# Ships named changes from this shared working tree (other agents' uncommitted work stays where it
# is) through a clean clone: commit there, bring the Vault level (scripts/after-commit.sh), run
# scripts/verify.sh, and only when it passes move this tree's branch to that commit and push it.
# Nothing is pushed after a failed verify: there is no step to skip (the user, 2026-12-15).
#
#   scripts/ship-from-clone.sh -m "message" -- path ...
#   scripts/ship-from-clone.sh -F message-file -- path ...
#   scripts/ship-from-clone.sh -F message-file -p my.patch -- path ...
#
# -p is for a file that also holds someone else's uncommitted change: a git patch against HEAD with only
# the part to ship. The file isn't named among the paths, and the rest of it stays here, uncommitted.
#
# Each path's changes against HEAD go in, new files too; nothing else does. The verify log is kept
# in AURA_SHIP_LOGS (or ~/Library/Logs/aura-ship), named by the commit. The clone is removed at the end.
set -eu
set -o pipefail
repo="${0:A:h:h}"
message=""
patch=""
while (( $# )); do
  case "$1" in
    -m) message="$2"; shift 2 ;;
    -F) message="$(<"$2")"; shift 2 ;;
    -p) patch="${2:A}"; shift 2 ;;
    --) shift; break ;;
    *) break ;;
  esac
done
paths=("$@")
patched=()
if [[ -z "$message" || ( ${#paths} -eq 0 && -z "$patch" ) ]]; then
  echo "usage: ship-from-clone.sh -m message | -F file [-p patch] -- path ..." >&2
  exit 2
fi

if [[ -n "$patch" ]] && ! git -C "$repo" apply --check --reverse "$patch"; then
  echo "ship: what $patch changes isn't in this tree, so the tree would undo it" >&2
  exit 1
fi

if [[ ! -x "$repo/.git/hooks/pre-push" ]]; then
  echo "ship: the push gate isn't installed: ln -s ../../scripts/pre-push.sh .git/hooks/pre-push" >&2
  exit 1
fi
branch="$(git -C "$repo" symbolic-ref --short HEAD)"
start="$(git -C "$repo" rev-parse HEAD)"
work="$(mktemp -d "${TMPDIR:-/tmp}/aura-ship.XXXXXX")"
trap 'rm -rf "$work"' EXIT
trap 'exit 130' INT TERM HUP
clone="$work/Aura"  # the name matters: tests and packets expect a checkout called Aura
logs="${AURA_SHIP_LOGS:-$HOME/Library/Logs/aura-ship}"
mkdir -p "$logs"

git clone -q "$repo" "$clone"
git -C "$clone" checkout -q "$start"
git -C "$clone" checkout -q -B "$branch"
git -C "$clone" remote set-url origin "$(git -C "$repo" remote get-url origin)"  # tests read the URL
git -C "$clone" remote set-url --push origin "no-push:ship-from-the-main-checkout"  # the clone never pushes

# The named paths: changes to tracked files as one patch, then new files copied as they are.
if [[ -n "$patch" ]]; then
  git -C "$clone" apply --index "$patch"
  patched=("${(0)$(git -C "$clone" diff --cached --no-renames --name-only -z)%$'\0'}")
fi
if (( ${#paths} )); then
  git -C "$repo" diff --binary HEAD -- "${paths[@]}"
fi > "$work/changes.patch"
if [[ -s "$work/changes.patch" ]]; then
  git -C "$clone" apply --index "$work/changes.patch"
fi
(( ${#paths} )) && git -C "$repo" ls-files --others --exclude-standard -z -- "${paths[@]}" | while IFS= read -r -d '' file; do
  mkdir -p "$clone/${file:h}"
  cp -p "$repo/$file" "$clone/$file"
  git -C "$clone" add -- "$file"
done
if git -C "$clone" diff --cached --quiet; then
  echo "ship: nothing to ship in ${paths[*]} $patch" >&2
  exit 1
fi
git -C "$clone" -c core.hooksPath=/dev/null commit -q -m "$message"
sha="$(git -C "$clone" rev-parse HEAD)"
echo "ship: committed ${sha:0:7} in a clean clone; bringing the Vault level and running verify"

# From here, the Vault describes the clone's commit. If the ship stops, it goes back to this tree's HEAD.
level_again() {
  echo "ship: putting the Vault back at ${start:0:7}" >&2
  (cd "$repo" && scripts/after-commit.sh) >/dev/null 2>&1 || echo "ship: run scripts/after-commit.sh here" >&2
}
trap 'level_again' ZERR
(cd "$clone" && scripts/after-commit.sh)
trap - ZERR
log="$logs/$sha.log"
if ! (cd "$clone" && AURA_SHIP_CLONE="$(pwd -P)" scripts/verify.sh) > "$log" 2>&1; then
  level_again
  echo "ship: verify FAILED on ${sha:0:7}; nothing was pushed. Log: $log" >&2
  tail -20 "$log" >&2
  exit 1
fi
if ! "$repo/scripts/verify-stamp.sh" check "$sha"; then
  echo "ship: verify passed but wrote no stamp for ${sha:0:7}; nothing was pushed. Log: $log" >&2
  level_again
  exit 1
fi

git -C "$repo" fetch -q "$clone" "refs/heads/$branch"
if [[ "$(git -C "$repo" rev-parse HEAD)" != "$start" ]]; then
  echo "ship: $branch moved during verify; nothing was pushed. ${sha:0:7} is verified: merge or redo." >&2
  level_again
  exit 1
fi
# Move the branch, then set only the shipped paths' index entries: others' staged and unstaged work stays.
git -C "$repo" update-ref "refs/heads/$branch" "$sha" "$start"
git -C "$repo" reset -q "$sha" -- "${paths[@]}" "${patched[@]}"
git -C "$repo" push -q origin "$branch"
echo "ship: pushed ${sha:0:7} to origin/$branch (verify passed; log: $log)"
