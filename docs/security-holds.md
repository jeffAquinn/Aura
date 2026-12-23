# T2 · Local file holds

This is a development checkpoint. A hold restricts a file in Aura. It leaves the original on disk and does not scan, repair or quarantine it at the OS level. Use a synthetic Vault until the containment demonstration passes.

## Owner controls

Run these commands from a private local Mac terminal in the checkout, with the same Vault and data directory settings as the Aura server. Each command requires an interactive terminal, the Swift toolchain and successful macOS device-owner authentication. Keep computer sharing and agent control away from this terminal. The app has no hold-management API or tool.

```sh
uv run python -m aura.holds flag "Project/example.md"
uv run python -m aura.holds list
uv run python -m aura.holds release CASE_ID
```

Flag returns a random case ID. Keep it for review. List prints active IDs, SHA-256 digests and creation times in Unix nanoseconds. Release takes one full ID. Identical copies and the original normalized location remain blocked while any matching case is active. Releasing a case never clears a Governor decision. A path entered on the command line can remain in shell history.

Under Aura's private data directory, the security-holds folder contains a checksummed ledger. It keeps fingerprints and timestamps, including released records. The separate initialization marker helps detect a lost ledger. Never remove either to clear a case. If unavailable, stop work and recover the matched pair from a trusted backup. A missing or unreadable store cannot be treated as empty. Losing both files before restart is indistinguishable from first installation. A program already running as the same user can bypass these local controls.

## Records of file use (T4, in progress)

Aura keeps a record of which conversation or job was given which file version, and what it wrote afterwards, in `lineage.sqlite` in her private data directory. A hold follows these records: a file written from held content is refused like the held file, and a conversation that read held content cannot continue. The records hold fingerprints, path keys and sequence numbers. They hold no file names and no content, and they are never pruned.

Flagging a file also notes, beside the hold ledger, which record file the hold was made against. If that record file is later lost, damaged or restored from an older backup, Aura cannot show which work is separate, so every answer is "scope uncertain" while a hold is active. While that lasts, a conversation or plan is not reused, and any Vault file modified since the held content could first have been read is withheld as well, because it may have been written from it. That line is the held file's creation or its last change, whichever is earlier, or an earlier use of it that the records still show. Older files stay readable. New files can still be written, and an older file can still be overwritten. A hold placed before that time was stored (before 23 December 2026) has no such line: for it every Vault file is withheld until you flag the same, unchanged file again, which stores the time on that hold and narrows what is withheld; nothing needs to be released first. Two known limits: a file whose modification time was set back by a tool (`cp -p`, `touch -t`) falls outside the line, and so does what was made from a file before an editor other than Aura saved it by replacing it, which gives the file a new creation time. To take the records as complete again, run:

```sh
uv run python -m aura.holds trust-records
```

It needs the same owner authentication as the other commands and is written to the audit log. Chats and plans from before these records existed have an unknown history: you can still open them, and while any hold is active Aura will not reuse them.

## Current limits

- Server-side Vault reads, granted reads, search, Wisdom, shelf, workspace preparation and publication have content checks. An indirect or previously exported copy can still exist. File names may remain visible. Search can omit large documents when a bounded read cannot verify their entire contents.
- During a hold, broad Vault mounts, Developer and check launches, checked skills and ChatView workspace refreshes are conservatively restricted. This may delay unrelated work. Scoped inputs and dependency tracking are later tickets.
- This version does not revoke running processes, recall provider data, invalidate every derivative, serialize all concurrent effects or cancel pending approvals across restarts. Stop affected work before placing or releasing a hold. The writable HOL shell, external programs and Drive sync remain outside enforcement.
- Run the focused suite with `uv run pytest -q tests/test_holds.py`. The tests use synthetic files and simulated authentication failures. A manual owner-authentication and computer-use separation test remains necessary before release.
