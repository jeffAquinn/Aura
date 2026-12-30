# Aura on Windows: setting up the PC

This is for the first session on the Windows PC. It gets a WSL2 distro ready, runs Aura's server-side tests there, and makes the proofs that can only be made on a PC. The Windows app (`windows/Aura.App`) was built on the PC after this, from 2026-12-26.

The design is `docs/windows-design.md` (revision 3, written for Aura's review; its copy in the Vault is the same). What is proved where is in `docs/security-platforms.toml`. How the app looks is not in the design: the Mac app's own views (`app/Sources/AuraUI/`) are what the Windows app follows.

## 1. What is and isn't ready

- **Ready:** the server runs on Linux. Phase W0 made it so and proved it in a Linux container on the Mac: where Aura's folders go, the calls only macOS had, a hold's line without the Mac's creation times, a Vault on the wrong disk refused, the secrets store pinned, removed files given a place.
- **Built, and tested without the PC:** the part of the app that needs no window (section 7): the library that reads the server's answers and keeps the card rules, the link to the server, and the stores for the conversation and the saved chats.
- **Built on the PC since (2026-12-26 to 2026-12-29):** the Windows app's windows (WPF, laid out as the Mac's panel); keeping keys in Windows Credential Manager, which the server asks for over the app's pipe; and placing or releasing a hold with a key Windows Hello protects (`python -m aura.holds`, answered in the app's Owner check). The user confirmed the PC's proofs of both on 2026-12-29. Both still block a release in `docs/security-platforms.toml` until Aura has reviewed them.
- **A lost owner key:** a key in Windows Hello can't be copied. `python -m aura.holds recovery-code` makes a recovery code while the key still answers, and `python -m aura.holds recover` enrols a new key with it. The app's Owner check says how, under "Lost-key recovery". With no code made, a lost key can't be replaced. Built 2026-12-29; not yet proved by hand on the PC or reviewed by Aura.
- **So on the PC, for now:** scratch folders only. Never the real Vault.

## 2. What you do by hand (about fifteen minutes)

These need your hands because they install things on Windows or sign you in.

1. **Windows 11, 22H2 or later.** Check in Settings, System, About.
2. **Install WSL2 with Ubuntu 24.04.** In PowerShell as administrator: `wsl --install -d Ubuntu-24.04`. Restart if asked, then choose a Linux user name and password.
3. **Open Ubuntu** (from the Start menu) and install the basics:
   `sudo apt update && sudo apt install -y git curl build-essential`
4. **Install uv** (the tool that runs Aura's Python): `curl -LsSf https://astral.sh/uv/install.sh | sh`, then close and reopen Ubuntu.
5. **Sign in to GitHub and get the code**, in your Linux home, not under `/mnt/c`:
   `sudo apt install -y gh && gh auth login`, then `gh repo clone <your Aura repository> ~/Aura && cd ~/Aura && git checkout windows`
6. **Install Claude Code in Ubuntu** and start it in `~/Aura`.
7. **Tell the session on the Mac two things** when you next talk to it: the PC's graphics card and its memory. They decide which local model the PC can run, later.

## 3. The first message for the session on the PC

Paste this to Claude Code in `~/Aura`:

> You are working on Aura's Windows version, on the PC, inside a WSL2 Ubuntu distro. Read `docs/windows-pc-setup.md`, `docs/security-platforms.toml` and `docs/windows-w0-baseline.md` first. Rules: use scratch folders only (`~/aura-scratch`), never a real Vault or a real key; set `AURA_SECRETS_BACKEND=memory` for anything that starts Aura; push only to the `windows` branch, never to main; change no code under `src/` without saying what and why in the commit. Start by running `uv sync --locked`, then `scripts/pc-proofs.sh`, and show me its summary. Then do the proofs in section 5 of the setup guide one at a time, asking me for each step that needs Windows itself. Commit the logs under `proofs/` to the `windows` branch and push.

## 4. What the script proves

`scripts/pc-proofs.sh` runs inside the distro and writes `proofs/<commit>/`:

| Log | What it shows |
|---|---|
| `disk-home-accepted`, `disk-windows-drive-refused`, `settings-may-start` | The distro's own disk is accepted, and a Vault under `/mnt/c` is refused by name |
| `creation-time` | `statx` gives a creation time on the distro's disk, and a save by replacing gets a new one (why Aura keeps its own record) |
| `device-number` | The disk's device number, to compare across a restart of WSL |
| `machine` | The machine is named as its package files name it (`x86_64` on most PCs) |
| `secrets-refused-without-a-store`, `secrets-scratch-store-says-so` | No store named means no start; the scratch store says that it is one |
| `removed-files` | A removed file goes beside the Vault by a rename that refuses to replace |
| `suite` | The whole non-live suite, in the distro |

A proof counts once you have looked at its log on the `windows` branch. None of them is a ticket's check.

## 5. The proofs that need Windows itself

Each is one line in `docs/security-platforms.toml` under `[prove_on_the_pc]`. The session on the PC writes down what it did and what it saw in `proofs/<commit>/by-hand.md`.

1. **The device number across a restart.** Run the script, then in PowerShell `wsl --shutdown`, open Ubuntu again, and run `stat -c %d ~`. Is it the number in `device-number.log`? (If it changes, Aura keeps it out of the record's key, as it does now.)
2. **The loopback port.** In Ubuntu: `AURA_SERVER_TOKEN=$(head -c 32 /dev/urandom | base64) scripts/pc-server-scratch.sh`. The script sets the four scratch folders and the memory store, and the server prints `AURA_READY port=N` and keeps running. From PowerShell, `curl.exe -i http://127.0.0.1:N/v1/status` must get an answer at once (a refusal, since no token is sent). From another device on your network, `http://<the PC's address>:N/` must not answer at all. Stop the server with Ctrl-C.
3. **The token on standard input with interop off.** Put `[interop]` `enabled=false` and `appendWindowsPath=false`, and `[automount]` `enabled=false`, in `/etc/wsl.conf`, then `wsl --shutdown`. The app will hand the server its token on standard input and keep that pipe open, and the server stops when the pipe closes. To do the same from PowerShell: `& { "a-test-token-of-at-least-thirty-two-characters"; Start-Sleep 600 } | wsl -d Ubuntu-24.04 -- bash -lc "~/Aura/scripts/pc-server-scratch.sh"`. It must print `AURA_READY port=N` and stay up for the ten minutes the pipe is held. (With automount off there is no `/mnt/c`: that is the point.)
4. **The server's lifetime.** While step 3's server is up, check from a second PowerShell window that it runs: `wsl -d Ubuntu-24.04 -- pgrep -f aura-server` prints a number. Close the first window. Within a few seconds the same command must print nothing: the server stopped with the pipe, and no copy is left holding the port.
5. **An edit from Windows.** With automount on again, run `scripts/pc-outside-edit.sh before` in Ubuntu: Aura's writer makes the note `Edit me from Windows.md` in a scratch Vault and records where it began. Open `\\wsl$\Ubuntu-24.04\home\<you>\aura-scratch\outside-edit\Vault` in Explorer, add a line to that note with Notepad and save it. Then run `scripts/pc-outside-edit.sh after`. It reads the edited note itself and must end with `PASS`: the note is either the same file, still in Aura's record, or another file that Notepad put in its place, which the record doesn't name, and either way a hold's line drawn from it starts no later than where the note began. Both runs are logged in `proofs/<commit>/outside-edit.log`, which also says which of the two Notepad did. Do it once more with another editor if you use one (VS Code, Obsidian).
6. **The hardened containers.** Later, with Docker Engine rootless or under gVisor in a distro of its own: the sandbox's own tests. Until that passes, web reading and `run_python` stay off in the Windows release.

**Containers beside the Vault (2026-12-30, the user's decision; Aura hasn't reviewed it).** The design keeps containers in a distro of their own, with the Vault not mounted there. The HOL Terminal can't run that way: its container mounts the Vault, and Create's containers mount a copy of it. So for the HOL work the user had rootless Docker installed in the server's own distro as well: `uidmap`, lingering switched on for the distro's user, then `dockerd-rootless-setuptool.sh install` as that user. The system's Docker daemon was left as it was. The setup makes `rootless` the Docker CLI's context for that user, so the server finds the rootless daemon without `DOCKER_HOST`.

Under rootless Docker a container's root is the distro's user, and every other id in the container is a spare id that owns nothing on the host. So there the HOL terminal's container and the Developer's containers (Claude Code, Codex, the agreed checks) run as their own root, with every capability dropped (`sandbox.rootless`, `hol_terminal.py`, `developer/container.py`). The daemon is asked which kind it is before each container, and a daemon run by root is started as before. On the PC these pass against the rootless daemon: the sandbox's ten real-container tests, the terminal's, the Developer container's isolation test for both engines, and a test that the Developer's container writes its workspace and a check reads a private one. No test there has run Claude Code or Codex itself: those use an account. Until Aura has reviewed this, only scratch Vaults are used with it.

## 6. What comes back to the Mac

The `windows` branch with `proofs/<commit>/`, and anything that failed, in words. Nothing is merged into main from the PC: changes to Aura itself are made on the Mac, where the full gate runs, and reach the PC by merging main into `windows`.

## 7. The app's code that is already there

Under `windows/` (C#, .NET 10). None of it is needed for sections 2 to 5, and none of it has a window yet.

- **`Aura.Core`:** reads the server's answers, builds the app's requests, reads a turn's stream, and keeps the rules for an approval card.
- **`Aura.Client`:** `ServerLink`, the one class that touches the network, and the stores for the conversation and the saved chats.
- **`Aura.Core.Tests`:** their tests, held to the recorded examples in `contract/v1/`.

GitHub runs the tests on Windows and on Linux at every push to `main` and to `windows`, and one more job runs the link against Aura's real server with a scripted model. So the PC has nothing to prove here. To run them on the PC all the same, from a checkout on the Windows side with the .NET SDK that `windows/global.json` names: `cd windows`, `dotnet restore Aura.Core.Tests --locked-mode`, then `dotnet run --project Aura.Core.Tests --no-restore -c Release`. One test is passed over there: it needs the scripted server, which GitHub and the Mac start in a container.

What the PC is needed for comes after the proofs of section 5: the windows themselves, the start-up exchange between the app and the server, and keys travelling through the app's pipe.

