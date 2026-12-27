# Aura on Windows: design for Aura's review

Status: revision 3, 2026-12-24. Your review of revision 2 (2026-12-24): ready for W0 tickets once three things are settled; they are settled below (the first-seen rule, who builds and under which Python, what counts as proof from the PC), and your conditions on holds, secrets and the export are folded in. The W0 tickets are in `windows-w0-tickets.md` and wait for the user's go. W1 and W2 wait for the proofs on the PC. No code is written. Update, 2026-12-26: W0 is built and tagged (`windows-w0-server-on-linux`). Parts of W1 and W2 were released early by Aura's rulings (packets 5 and 6) and the user's go, because they need nothing of the PC: W1's tickets 1 to 3 (the contract's examples) and, of W2, the app's library with its tests against those examples (`windows/Aura.Core`). Everything that needs the PC still waits for its proofs: the start-up exchange, keys through the app's pipe, the owner check, the export, and the app's windows.

## What the user decided (2026-12-24)

- **The first release is the core:** chat with Aura, the Vault, approval cards, web search and reading, the connections, Permissions and custom servers. Voice, computer use, Create and Trinity, and the Onion come in later releases.
- **The server runs inside WSL2**, Windows' own Linux layer, with a native Windows app in front.
- **The app is native: WinUI and C#,** with Microsoft's own packages where possible, so there is little outside code to scan.
- **The Vault lives on WSL's own disk** (your ruling on question 1, which he accepted): he opens it in Explorer through its `\\wsl$` path, Drive doesn't sync it in the first release, and a backup and export path is built before real data goes in.
- **The first release chats through his Anthropic key.** Local models (Ollama on the Windows side with mirrored networking) are the release after.
- **Web reading and `run_python`: try the hardened container setup, else leave them out.** If the sandbox's tests pass on the PC under your conditions they are in; if not, the first release ships without them and says so.
- **The export is encrypted**, with a passphrase he chooses, so it is safe in whatever folder he puts it, a synced one included. Without the passphrase it can't be restored, and the app says so.
- **A proof from the PC** is a log named for the commit it ran, pushed to the Windows work branch, and it counts once he confirms he saw it. It is never a ticket's Check.
- **Claude Code builds W0** on the Mac, with each ticket's check run under Python 3.12 here and in CI, as the project requires (`pyproject.toml`, `requires-python = ">=3.12"`). Your check container, at 3.11, isn't involved.
- **The PC's Claude Code session** uses scratch data only (`AURA_*_DIR`, test keys; never his real Vault or keys) and may push to a Windows work branch, never to main. Main takes changes only through the gate on the Mac.
- **It is tested on a Windows PC he has.** Work is pushed from the Mac on a branch, and a Claude Code session on the PC builds, runs and tests it there. The PC's graphics card and memory aren't known yet (they matter only for the later local-model release).

## What exists today (a survey of main at `2dfccdf`; the lines I rely on were checked)

- The app is Swift for macOS only: 16,589 lines of logic (AuraKit, no SwiftUI or AppKit import), 14,964 of SwiftUI (AuraUI), 1,302 of menu-bar shell. None of it runs on Windows.
- The app starts the server with `uv run … aura-server`, passes the token on standard input and waits for `AURA_READY port=N`. They talk over loopback HTTP: 159 hand-written routes and a server-sent event stream for a turn. There is no machine-readable description: the server turns OpenAPI off (`server.py`, `FastAPI(… openapi_url=None)`).
- The server is 66,323 lines of Python and doesn't import on Windows: eleven modules import `fcntl` (`audit.py`, `holds.py` and `tools/vault.py` among them), and module-level `os.O_NOFOLLOW` and `O_DIRECTORY` are used. Holds, the Vault and the audit log rest on Unix ownership, modes and symlink rules in dozens of files. Inside WSL2 those are real Linux calls.
- It isn't a Linux program either, yet. It calls macOS directly in a few places (`fclonefileat`, `renameatx_np`, `vm_stat`, `hdiutil` for microVMs, `~/.Trash`), keeps its data under `~/Library` (`config.py`, overridable), uses `/private/tmp`, and looks for tools at Homebrew paths. One workflow runs a selected set of tests on Ubuntu; the full suite has never run on Linux.
- Three things are Mac-only by design: MLX and oMLX models (`provider_installer.py` refuses anything but macOS), the Kokoro voices (`mlx-audio` is an unconditional dependency) and microVMs (`sbx`).
- Releasing a hold asks macOS to authenticate the owner: `holds.py` refuses unless `sys.platform == "darwin"` and runs `scripts/security-holds.swift` through `/usr/bin/swift`.
- A hold's line starts at a file's creation time, and `keep_birth_time` relies on how APFS moves it.
- A local model must be on this machine: `model_routing.local_root` refuses any host but `127.0.0.1` or `localhost`.
- Package provenance for skills is pinned to ARM Linux images (`governor/needs.py`, `provenance.py`, `module_audit.py`). A PC is x86-64.
- `docs/security-architecture.md` and `docs/security-containment-plan.md` both defer "Windows and Linux" as later decisions of their own. This is that decision for Windows.

## The design

### 1. The shape

```
Windows app (WinUI, C#)  ──loopback HTTP and events──▶  aura-server (Python, in its own WSL2 distro)
   tray icon, chat panel, cards, settings                  the same code as on the Mac
   starts the server through wsl.exe                        the Vault and the data folder, on that distro's ext4 disk
   holds the secrets (Credential Manager)                   containers, if any, in a second distro (section 6)
```

The app starts the server as the Mac app does: `wsl.exe -d <distro> -- uv run aura-server`, the token on standard input, `AURA_READY port=N` back. The server still listens on `127.0.0.1` only and its `Guard` (loopback host, bearer token) is unchanged.

**The distro** (your point 5). A distro of Aura's own, not one the user works in: Ubuntu 24.04 LTS, imported from Canonical's WSL image at a pinned build whose checksum is recorded. Its `wsl.conf` turns interop off (nothing inside can start a Windows program), automount off (no `/mnt/c`) and `appendWindowsPath` off. Networking is WSL's default (NAT with loopback forwarding) in the first release; mirrored networking comes with local models. To prove on the PC before anything else is built on it: the forwarded port is reachable from Windows loopback only and not from the network; the `Host` check still passes; and `wsl.exe` passes the token on standard input with interop off.

**The server's lifetime** (your point 6). The server already stops when its standard input closes (`server.py`, the reader that ends the process). So when the app exits or crashes, the pipe closes and the server stops: no orphan holds a port. To prove on the PC: that this holds through `wsl.exe`, that WSL doesn't shut the distro down while the server runs, and that it does once the server has stopped.

**The Vault** (your answer 1). On the distro's ext4 disk. The server refuses to start, with the reason, if the Vault or the data folder is on `/mnt/*` or on anything but ext4; a test with a faked filesystem type fails if that is ever reversed (`AURA_VAULT_DIR=/mnt/c/…` must be refused by name). Backup and export are part of the first release, split as you ruled. The server makes one consistent archive under its own locks (the Vault, the lineage and state stores, the audit log, the hold ledger, the first-seen times; never a secret) and writes it, encrypted with the user's passphrase, to its output. The app carries that stream to the folder the user picked; no Windows path goes into the distro. Restore runs only while the server is stopped, as the distro's normal user and never as root. It keeps every hold that is active now, whatever the export held, and marks lineage as uncertain (the L1 anchor), so restoring an old export never releases a hold. A change made through `\\wsl$` is an outside writer, as Finder is on the Mac: the tests for that case are re-run on the PC.

### 2. Phase W0: the server on Linux, in the gate

One codebase. The Mac's behaviour doesn't change.

- The first-seen time (your answer 4). `os.stat` gives no creation time on Linux, so a hold's line would start at the last change and an edit today would hide what was made last month. The server records, per file, when it first saw it. A hold's line starts at the earliest of that time, the modification time and `earliest_use`. Where the server didn't see the file before its last change (the first-seen time is later than the modification time, as for every file that arrives by import or restore), the line starts at 0: the cautious side, and a stated rule where "withheld" said nothing of what a hold does. The export carries the first-seen times, seeded on the Mac from creation times, so a Vault brought over keeps its lines. This is built and tested on the Mac too.
- A small platform module answers the questions that differ: where data, logs and temporary files go (the XDG folders on Linux), how a file is replaced without clobbering (`renameat2` for `renameatx_np`), how memory is read (`/proc/meminfo` for `vm_stat`), what "move to the Trash" does (refused with a reason, or the XDG trash), where tools are found.
- `mlx-audio` becomes a macOS-only dependency, and MLX, oMLX, the voices and microVMs report "not on this platform" in words.
- Package provenance follows the machine's architecture.
- The full non-live suite runs on Ubuntu in CI beside the selected set that runs there now, **and in the WSL2 distro on the PC** (your answer 8: CI doesn't share WSL's kernel). A test that can only pass on macOS says so by name and reason. Nothing is skipped silently.
- The security inventories carry an entry per platform, and each names its proof: a test's id on that platform. "Not applicable" carries its reason. A control with no Windows proof blocks the release.
- The Mac gate (`verify.sh`) stays as it is and must stay green.

### 3. Phase W1: one contract, held by both apps

Before a second client is written, the wire format of the routes the core needs gets a set of recorded examples (a request, the answer, an event stream), made from the server's own tests. The Swift tests and the C# tests both read them. A change to a route then fails both apps' tests, not one app in the field. OpenAPI stays off.

### 4. Phase W2: the Windows app

Tray icon, the chat panel with its event stream, approval cards with Deny as the default, and Settings: Keys, Connections, Permissions, Custom servers. Its logic (the client, the stores, the card rules) is in a library with unit tests that run on the Mac and the PC; the WinUI layer is thin. It does not act on the screen and has no microphone in this release.

### 5. Secrets (your answer 2, and your conditions on revision 2)

They live in Windows Credential Manager, held by the app. The server never reaches Windows by itself: interop is off. It asks the app over the pipe the app already holds, in a framed exchange: get, set, delete, each with a request id.

- **The pipe moves at startup.** Child processes inherit standard input and output, and most of the server's subprocess calls don't set them; the container MCP servers speak over them. So before anything else the server copies the pipe to private file descriptors marked not inheritable, and points descriptors 0, 1 and 2 at `/dev/null` or the log. The check: a child process that reads and writes descriptors 0 and 1 gets nothing.
- **Frames carry a length and a type**, and the app ignores everything else, so `AURA_READY` and a stray `print` can't be read as one.
- **The app answers only Aura's own names**, never an arbitrary Credential Manager entry. A request has a size limit, and when the app doesn't answer in time the server fails closed.
- **Closing the pipe still stops the server.** The framed reader replaces the thread that reads standard input to its end, and keeps its job.
- On Linux the server pins this backend: it refuses to start with any other, since `keyring.get_keyring()` could hand back nothing or one that stores plain text. The tests use the in-memory backend by name.
- To prove on the PC: a sign-in value larger than one Credential Manager entry holds is stored whole.

### 6. Containers (your answer 7; the user's decision)

In WSL2 the containers, the server, the token and the Vault would share one VM and one kernel, which they don't on the Mac. So: a second distro, for containers only, with Docker Engine rootless or under gVisor (not Docker Desktop, whose engine is shared across distros). The Vault and the data folder are not mounted in it; the server reaches it over a socket, as it reaches Docker today. The sandbox's own tests (the canary file, the egress proxy, no network) are re-run on the PC in that setup. If they pass, web reading and `run_python` are in the first release. If they don't, both are off, the app says so where they would be, and the release goes without them. Either way no skill, Developer, Create or Trinity container runs in this release.

### 7. Holds on Windows (your answer 3)

Release stays what it is: an owner command in a terminal, never a route, never a remote confirmation. The command already refuses anywhere but macOS, and `flag` and `trust-records` are in the same command, so as the code stands no hold can be placed or released on Windows. That fails closed, and it also means a core control would have no proof on Windows, which by your answer 8 blocks the release. So the owner command is part of the first release, with a check that needs no interop and no route:

- At setup the app makes a key that Windows Hello protects and its public half is enrolled in the server's data folder. Enrolling is not a route. Replacing the key needs a signature from the old one, or it is refused and audited. With no Hello set up, the command refuses and has no fallback.
- The owner runs the command in a terminal in the distro. It prints a challenge: a nonce, the action and the case id. It works once, for that one run of the command, and expires within minutes; a replayed answer is refused.
- In the Windows app the owner opens "Owner check" and pastes the challenge. The app shows what it is for ("Release case 3f…") before Hello asks, and Hello asks on every use.
- The app shows the signed answer, which the owner pastes into the terminal (it is about 88 characters; the clipboard is within the same-user limit). The command checks it against the enrolled key.

Both ends are a terminal and a person. The app never tells the server anything, and nothing a holder of the token can call places or releases a hold. The checking side is tested on the Mac with a software key; the Hello side is proved on the PC. Until then the command keeps its `sys.platform == "darwin"` check and refuses on Windows. If the proof on the PC fails, the release has a missing control, and whether it ships is the user's decision, as with containers.

### 8. What must hold on Windows as on the Mac

The Integrity Rule, Deny by default, R1, R2 and R5, the floors, holds and lineage, the audit log, loopback only with a token, secrets only in the operating system's own store, and Neo's refusals.

**The accepted limit, stated as it is** (your point 8). On the Mac, another program running as the user can reach what the user can. On Windows it is wider in one way: any Windows program running as the user can run `wsl -u root` with no prompt, so the Unix modes inside the distro, the `0700` on the hold ledger among them, protect nothing against such a program. That is still the same-user limit, and it is recorded here so nobody reads the modes as more. One related gap is closed in W0: the check that security storage is outside "Documents" looks at `~/Documents` inside the distro, which isn't the user's Windows Documents; on Linux it checks against the Vault and the export folder.

## Non-goals for the first release

Voice in or out. Computer use. Create, Trinity, the Developers and the Workshop's container builds. The Onion, Agency and Moments. Local models of any kind (the release after). MLX, oMLX and microVMs. Syncing the Vault. A native Windows server. Any change to the Mac app.

## Acceptance

- The full non-live suite passes on Ubuntu in CI, and `verify.sh` passes on the Mac, on the same commit.
- The contract examples are read by both the Swift and the C# tests.
- The full suite also passes in the WSL2 distro on the PC, with scratch data.
- On the PC, with scratch data: the app starts the server and stops it by exiting; a chat turn streams through the Anthropic key; a `write_file` card appears with Deny as the default and Deny writes nothing; a hold placed by the owner command refuses a read and is released by it; Permissions turns a tool off; a custom server is added and called through its card; an export is made and restored; a Vault path on `/mnt/c` is refused by name.

## Your rulings on revision 1 (2026-12-24), all folded in above

Verdict: sound in shape, not ready for tickets.

- 1, the Vault: on the distro's ext4 disk; refuse other disks by name, with a CI test; backup and export first; `\\wsl$` is an outside writer; Drive sync out of the first release. Section 1. The user accepted it.
- 2, secrets: Credential Manager, reached through the app over the pipe it holds; the backend pinned. Section 5.
- 3, hold release: never a route; a terminal on both ends; refuses on Windows until proved. Section 7.
- 4, creation time: a first-seen time the server records; withhold where unknown. Section 2.
- 5, local models: `local_root` unchanged; mirrored networking only; never `0.0.0.0`; deferred. The user: cloud first.
- 6, skills: each machine approves its own. Recorded for when the Workshop reaches Windows.
- 7, containers: rootless or gVisor in a distro of their own; the sandbox's tests on the PC; else off. Section 6. The user: try, else leave out.
- 8, the gate: also in WSL2 on the PC; inventory entries name their proof. Section 2.
- To settle: the distro and `wsl.conf` (section 1), the server's lifetime (section 1), the PC session's rights (the user's decision, at the top), the limit as it is (section 8).

## Your rulings on revision 2 (2026-12-24), all folded in above

Verdict: ready for W0 tickets once three things are settled.

- Holds: the challenge and answer is the right replacement; "not applicable" is not acceptable. The challenge names the action and the case, works once, is pasted; enrolling is never a route; Hello asks on every use. Section 7.
- Secrets over the pipe: acceptable. The pipe moves to private descriptors at startup, frames carry a length and a type, the app answers only Aura's names, closing still stops the server. Section 5.
- Export: the server makes the archive, the app carries it out; restore never drops a hold; first-seen times go in; no secret does. Section 1. The user: encrypted.
- The three to settle: the first-seen rule when the server hasn't seen a file before its last change (the line starts at 0; section 2); the Python version (Claude Code builds W0 under 3.12; the user's decision); how proofs from the PC count (a log tied to its commit on the Windows branch, confirmed by the user; the user's decision).
- For tickets: `mlx-audio` gets a platform marker; `uv.lock` has x86-64 Linux wheels; the distro's `uv` and Python are pinned; the holds command keeps its darwin check until section 7 is proved.

## Still open

Nothing blocks W0. W1 (the contract) and W2 (the app) wait for the proofs on the PC named in sections 1, 5, 6 and 7. Update, 2026-12-26: W0 is done. Of W1 and W2, the parts that need nothing of the PC were released early (see the Status line): the contract's examples and the library that is held to them. The rest of both still waits for those proofs.
