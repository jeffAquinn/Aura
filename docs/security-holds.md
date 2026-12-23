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

## Records of file use (T4)

Aura keeps a record of which conversation or job was given which file version, and what it wrote afterwards, in `lineage.sqlite` in her private data directory. A hold follows these records: a file written from held content is refused like the held file, and a conversation that read held content cannot continue. The records hold fingerprints, path keys and sequence numbers. They hold no file names and no content, and they are never pruned.

Flagging a file also notes, beside the hold ledger, which record file the hold was made against. If that record file is later lost, damaged or restored from an older backup, Aura cannot show which work is separate, so every answer is "scope uncertain" while a hold is active. While that lasts, a conversation or plan is not reused, and any Vault file modified since the held content could first have been read is withheld as well, because it may have been written from it. That line is the held file's creation or its last change, whichever is earlier, or an earlier use of it that the records still show. Older files stay readable. New files can still be written, and an older file can still be overwritten. A hold placed before that time was stored (before 23 December 2026) has no such line: for it every Vault file is withheld until you flag the same, unchanged file again, which stores the time on that hold and narrows what is withheld; nothing needs to be released first. Two known limits: a file whose modification time was set back by a tool (`cp -p`, `touch -t`) falls outside the line, and so does what was made from a file before an editor other than Aura saved it by replacing it, which gives the file a new creation time. To take the records as complete again, run:

```sh
uv run python -m aura.holds trust-records
```

It needs the same owner authentication as the other commands and is written to the audit log. Chats and plans from before these records existed have an unknown history: you can still open them, and while any hold is active Aura will not reuse them.

### Who is on record

Each piece of work has its own name in the records, and a hold follows the links between them.

| Work | Name in the records | What is recorded |
|---|---|---|
| A conversation | `thread:<id>`, and `chat:<id>` once saved | What its tools read and wrote. |
| A Developer vault task | `job:v-<id>` | The copy it was given and what it wrote back. Linked both ways with the conversation that started it. |
| A Developer build | `build:b-<id>` | The installed skill it was given and what the Workshop copied into the Vault for it. |
| A Neo session | `neo:h-<id>` | Its whole copy of the Vault, a staged source, files put back, and what a Ship wrote. |
| Neo acting through the Aura app | `neo:app` | Linked both ways with every session, and with the open conversation when he reads or speaks in it. |
| A plan | `plan:p-<id>` | Whoever wrote into it and whoever was shown its text. Its copy in `_scratch/Plans/`. |
| A Resolution entry | its plan; a review finding follows the session whose review gave it (`neo:h-<id>`) | The index and the graph are `resolution:files`, made from plans alone. A finding's text is in no Vault file; it is linked into each session whose Neo or reviewers are given it, and is used nowhere once its session is stopped. Every session is linked both ways with `neo:app`, so a hold that reaches any session reaches every session's findings until it is released: that costs availability, never safety. |
| A concept | `concept:CL-<n>`, and `concept_copy:CL-<n>` for its copy with the cases | Who proposed it, whose prompt it reached, who added a case. |

A plan, a concept or an entry that a hold reaches is shown to no model. Its copy in the Vault is left as it is and is refused when read, searched, listed or copied for a job. The user can still see it in the app and can stop, drop or retire it.

`docs/security-writers.toml` lists every function in the backend that writes a file, and for each one that writes into the Vault, who answers for what it writes. `tests/test_security_writers.py` fails when a writer is missing from the list, sets a file's time, or copies into the Vault without keeping the creation time and setting a new modification time.

### The outbound ledger

Before content leaves this Mac, or goes to another program on it, Aura records the attempt: whose content it is, the class of the destination and the time. It never records an address or the content. When the send ends the record is settled: confirmed, unknown when it was stopped or answered with an error (the content had gone by then), or failed when nothing was transmitted. If the attempt cannot be recorded, nothing is sent.

| Send | Destination class |
|---|---|
| A model request to a provider off this Mac | `model:<provider>` |
| A Developer engine's run in its container | `engine:<vendor>` |
| A request to Google, Slack or Discord, and Aura's reply sent to Slack | `connector:<service>` |
| A web search, and a page read by the Web Reader | `web:<service>` |
| An action in another app (computer use) | `computer` |
| A Ship into the Vault, which Drive syncs | `ship` |

Requests to models that run on this Mac are not on the ledger. The blueprint proposal, which is sent the goal as you typed it, is not on it.

## Current limits

- Server-side Vault reads, granted reads, search, Wisdom, shelf, workspace preparation and publication have content checks. An indirect or previously exported copy can still exist. While a hold is active, a file that would not be read is not listed by name either; names can still appear in the Map of the Ascent's index, the change history, the audit log and commit messages. Search can omit large documents when a bounded read cannot verify their entire contents.
- During a hold, broad Vault mounts, Developer and check launches, checked skills and ChatView workspace refreshes are conservatively restricted. This may delay unrelated work. Scoped inputs and dependency tracking are later tickets.
- This version does not revoke running processes, recall provider data, invalidate every derivative, serialize all concurrent effects or cancel pending approvals across restarts. Stop affected work before placing or releasing a hold. The writable HOL shell, external programs and Drive sync remain outside enforcement.
- Run the focused suite with `uv run pytest -q tests/test_holds.py`. The tests use synthetic files and simulated authentication failures. A manual owner-authentication and computer-use separation test remains necessary before release.
- A conversation, plan, concept or entry from before the records has an unknown history. A conversation whose prompt one of them reaches takes that on, and is then not reused under any later hold until it is released.
- A Neo session's input is its whole copy of the Vault. Once Trinity's reply joins a conversation, or Neo speaks in it, a later hold on any file that was in that copy holds that conversation for models. You can still read it, and a new chat is not affected.
- What Neo reads through the Aura app while no hold is active (a build's specification, a task's diff) is not linked to him. Under a hold he is kept to the open conversation and his own sessions.
- The crew's skills written into a session's workspace are not recorded as its inputs.
- The route map `docs/security-routes.toml` says for each surface whether its holds are verified, with the tests that prove it, and what is not covered yet.
