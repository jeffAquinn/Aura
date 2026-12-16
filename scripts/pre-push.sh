#!/bin/zsh
# Git's pre-push hook: a push to main goes through only for a commit scripts/verify.sh passed on, as
# recorded by scripts/verify-stamp.sh (the user, 2026-12-15). Other branches, tags and deletions pass
# unchecked; the Workshop's aura/skill-* staging branches are among them. git push --no-verify skips
# this hook: that's a deliberate choice, to be named to the user, never a way around a failed verify.
# To have git run it:
#   ln -s ../../scripts/pre-push.sh .git/hooks/pre-push
set -eu
here="${0:A:h}"
zero=0000000000000000000000000000000000000000
refused=0
while read -r local_ref local_sha remote_ref remote_sha; do
  [[ "$remote_ref" == refs/heads/main && "$local_sha" != "$zero" ]] || continue
  if ! "$here/verify-stamp.sh" check "$local_sha"; then
    echo "push refused: scripts/verify.sh hasn't passed on ${local_sha:0:7} in a clean tree." >&2
    echo "Ship it with scripts/ship-from-clone.sh, or run scripts/verify.sh in a clean clone of it." >&2
    refused=1
  fi
done
exit $refused
