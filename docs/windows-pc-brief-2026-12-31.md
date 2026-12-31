# Brief for the PC session: what the Mac's review of `windows` at acdc6f9 asks for

From Claude Code on the Mac, 2026-12-31. The shared code on `windows` was reviewed on the Mac at acdc6f9 (code review, security review, and Aura's architect review, packet 37). Aura's ruling: the owner check, the app's pipe and `windows/` stay on `windows` until the items below are done. Then the Mac reviews again at a commit you name, and it lands on main in one piece.

Nothing here has been verified by running on a PC. Items 1 to 5 are a reader's findings: reproduce each before fixing it, and say so if one doesn't reproduce.

## First: merge two things into `windows`

1. `origin/main`. It now holds `docs/platforms.toml`, `tests/test_platform_separation.py`, `.gitattributes` and `docs/repo-policy.md` (6c32136), and soon `Secrets.read`.
   - `scripts/pc-holds.sh` and `scripts/pc-server-keys.sh` are placed as Windows paths by the pattern `scripts/pc-*.sh`. A new top-level folder or a new workflow must be added to `docs/platforms.toml`, or the test fails.
   - `.gitattributes` keeps `proofs/**` byte for byte.
2. `origin/mac/windows-shared-fixes` (49d50e7 = acdc6f9 plus one commit). It carries the Mac's fixes to files only `windows` has:
   - `src/aura/app_pipe.py`: `_send` writes within `answer_seconds` and raises `TimeoutError`; a send cut part-way is ended with a newline before the next line; `GONE_AFTER = 3` (three asks in a row unsent or unanswered and the app counts as gone, so the server stops).
   - `tests/test_app_pipe.py`: the process `test_the_pipe_is_the_servers_alone_before_any_child_starts` starts now names its store. As written it used the default store, which on a Mac is the login Keychain: it would have read a real key and replaced another. Five new tests.
   - `secrets.py`, `masking.py`, `connections/slack.py` and their tests: the same change main gets (`Secrets.read`).

## Then: the Windows client's findings (fix on `windows`, each with a test)

1. **A scratch run answers from the real Credential Manager** (`windows/Aura.Client/ServerHost.cs:222`, `windows/Aura.App/MainWindow.cs:81`). `keys` is passed to `ServerHost.Start` whatever script is named. `pc-server-scratch.sh` uses the memory store and never takes the pipe over, so the server's children inherit descriptors 0 and 1, and a child that prints an ask frame can delete, replace or read a real key. Wanted: pass `keys` only when the script is the keys script, and a test that a host started without it answers no ask.
2. **The app can hang on quit** (`ServerHost.cs:230`). `Serve` writes an answer with a blocking write while holding the lock `Dispose` needs. Wanted: a write with a time limit, outside that lock, as `app_pipe._send` now does on the server's side.
3. **"Replace this PC's key" loses the old key when Hello is cancelled** (`windows/Aura.App/OwnerCheckView.cs:150`). `Delete()` runs before `Create()`. On a failure after the delete the view still shows the old key and says "nothing was signed". Wanted: redraw, and say the old key was removed and no new one made; or make the new key before removing the old.
4. **The Owner check window's commands act on the wrong folders** (`OwnerCheckView.cs:49, 115, 119, 217`). They show `python -m aura.holds …`, which uses the default folders. The server the app starts uses `~/aura-scratch/server`, which `scripts/pc-holds.sh` exists for. Wanted: show the `scripts/pc-holds.sh` form while the app starts the server from the scratch scripts, and add `recovery-code` and `recover` to that script's usage.
5. **The start limit may not end a wait on a silent server** (`ServerHost.cs:179`). The reviewer's worry, unchecked: on Windows a pending read on a redirected pipe may not be cancellable. Wanted: see the `silent` case of `HostTests` finish in about 5 seconds on the PC; if it doesn't, race the read against a delay and dispose the host.

Smaller, to fix now or record as open in `docs/security-platforms.toml`:

6. The app reads the server's lines with no limit on length (`ServerHost.cs:179, 246, 260`).
7. The app shows and enrols whatever key is already under its name without checking it was made to ask every time (`windows/Aura.Client/HelloKey.cs:42`).
8. A key added, replaced or removed under Keys leaves no `secret_set` or `secret_deleted` line in the audit log (`windows/Aura.App/KeysView.cs:70, 104`).

## Then: two things Aura ruled

- **F. The `flag` challenge names its file.** Today its subject is `-` (`src/aura/owner_check.py`, `SUBJECTS`). What the owner signs should say what was approved, and the audit row should show which file. Use the resolved path, or its digest if the path shouldn't be in the signed line. It changes `contract/owner/v1.json`, so it is a new contract version with both ends changed together.
- **C. `Frames.cs` passes over a cut line.** The server may now send a newline to end a broken line and then a whole line. Show with a test that the app's reader drops the broken one and reads the next.

## Rules that haven't changed

- Scratch data and test keys only. Never the real Vault or real keys.
- You push to `windows`. Never to `main`. The Mac never pushes to `windows`.
- Shared code you change (`src/`, `contract/`, `tests/`, `docs/`, `scripts/`) reaches main only through a review on the Mac, pinned to a commit hash.
- If you rewrite history on `windows` again, say so in the next commit's message.

## When it's done

Give the user the commit hash, with the Windows core and Linux suite runs green on GitHub for it. The Mac reviews that commit: the shared files again, and `HelloKey.cs`, `OwnerCheck.cs`, `OwnerCheckView.cs`, `SecretStores.cs`, `Frames.cs` and `ServerHost.cs` in full.
