# Keys in Credential Manager and holds with Windows Hello, commit e40c356

2026-12-26, on the PC, in the Windows app and a terminal in the WSL2 distro. These are the proofs for `secrets-store-kept` and `hold-owner-command` in `docs/security-platforms.toml`. They were made on the files that e40c356 commits, with scratch folders only (`scripts/pc-server-keys.sh`, `scripts/pc-holds.sh`).

**Result: a key saved in the app stayed in Credential Manager across a restart and was removed from it; a hold was placed and released only with the answer of the key in Windows Hello, and a wrong answer was refused.** Nothing counts until the user has looked at it.

Claude Code drove the app's window through Windows' UI Automation: it pressed the buttons and copied the lines between the app and the terminal, as the owner would by hand. Each time Windows Hello asked, the person at the PC answered it. No log of the window was kept, so this note is what was seen, written from that session's record. The audit lines are quoted from the scratch server's log. This note leaves out the key's fingerprint and the case's id.

## Keys

| Step | What was seen |
|---|---|
| A test key saved under Keys | The server then reported that key as set |
| The app closed and started again | The key was still set |
| Remove | The key was gone from Credential Manager |
| A search of everything the server wrote for the test key's text | No file held it |

The key was a made-up test value, never a real one.

## The owner check

| Step | What was seen |
|---|---|
| Set up the owner key, in Owner check | Windows Hello asked, and the app then showed its key line |
| `scripts/pc-holds.sh enrol` | The terminal asked for the key line and printed a challenge. The app said what it asked, Windows Hello asked, and the answer was accepted. Audit: `owner_key_enrolled` at 02:39:25 UTC on 2026-12-27 |
| `scripts/pc-holds.sh flag <file>` | The same exchange, and the hold was placed. Audit: `vault_hold_flagged` at 02:39:40 |
| An action answered with 342 letters that no key had signed, while the hold was in place. Which action it was is not in the record | Refused, and nothing was changed |
| `scripts/pc-holds.sh release <case>` answered by the app | Released. Audit: `vault_hold_released` at 02:40:40 |

`owner-key.json` in the scratch data folder holds the key's public half and can be read and written by its owner only (mode 600).

## What this doesn't show

- **The refused answer in the audit log.** A wrong answer to `flag`, `release`, `list` or `trust-records` writes no audit line: only a refused replacement of the key does. The refusal above was seen in the terminal and nowhere else.
- **The fixes made after the reviews.** The security, code and correctness reviews came after these steps, and their fixes are in e40c356 and the commit after it. The keys steps were done before those fixes, and the record doesn't say that each was done again after them. The tests cover the fixes.
- **Replacing the key.** `enrol` with a key already enrolled was run only in tests, with software keys.
- **A lost key.** After a Windows Hello PIN reset or a cleared TPM the enrolled key can't answer, and every action is refused. Nothing here says how the owner recovers. Open, for the user to decide.
- **A real Vault or a real key of Aura's.** Scratch folders and a test key only. The owner key in Windows Hello is a real one, enrolled only in the scratch data folder.
- **The Keys tab in the audit log.** Setting or removing a key there never reaches the server, so no audit line is written.
- **Another PC, or Windows Hello with a face or a fingerprint.** One PC, and whichever way its Windows Hello asked.

## The earlier folders

`proofs/1baa819/` is named for the commit that is b7a5b0c in the branch's history now.
