---
name: vault-integrity
description: Checks, read-only, that a change to one Vault file did exactly what was intended and touched nothing beside it, by fingerprinting the file and its folder before the write and comparing after. Use at Verify, around a write to the Vault the user approved.
---

# Vault integrity

Claude Code version of Aura's `vault_integrity` skill (v1.1.0): loop stage 5, Verify (`docs/workflow-loop.md`; `docs/specs/vault-integrity.md` in the Vault). It runs twice around one approved write and writes nothing itself.

## Before the write: fingerprint

1. **Resolve the file's path inside the Vault.** Refuse a path that leaves the Vault or passes through a symbolic link, and a path that is a folder.
2. **Record the SHA-256 and size** of every regular, non-hidden file directly in the file's folder (500 at most; say so if the folder holds more). The target may not exist yet.
3. **Keep that record** as the baseline, with the folder it is for.

```
find "<folder>" -maxdepth 1 -name $'*\n*'
find "<folder>" -maxdepth 1 -type f ! -name '.*' | LC_ALL=C sort | head -n 500 | while IFS= read -r f; do
  printf '%s  %s  %s\n' "$({ shasum -a 256 || sha256sum; } 2>/dev/null < "$f" | cut -d' ' -f1)" "$(wc -c < "$f" | tr -d ' ')" "${f##*/}"
done
find "<folder>" -maxdepth 1 -type f ! -name '.*' | wc -l
```

The first command must print nothing: a name that holds a line break can't be recorded one file to a line, so stop and say so. Each line of the second is a file's SHA-256, its size in bytes and its name: the first 500 in name order. It reads each file from standard input, so the hash is the file's own whatever its name, and it runs on macOS and Linux. The last command counts the files; over 500, say that only the first 500 were checked. `-type f` leaves out links and folders, as Aura's skill does.

## After the write: compare

1. **Fingerprint the same folder again.** A baseline for another folder is refused: take a new one.
2. **The target.** With an expected SHA-256, or the exact expected text (200,000 characters at most; give the SHA-256 for more), say whether the file holds exactly that. With neither, say it was compared with the baseline only.
3. **Side effects.** Every other file in the folder that was added, removed or changed since the baseline.

## Verdict

| Status | When |
|---|---|
| safe | No other file changed, and the target isn't shown to differ from what was expected |
| unsafe | Any side effect, a target that doesn't hold the expected content, or a path or baseline that was refused |

Report the status, the target's path, whether its content matched, and each side effect as `file (added | removed | changed)`. A write that fails this check goes back to the user before anything else is written.
