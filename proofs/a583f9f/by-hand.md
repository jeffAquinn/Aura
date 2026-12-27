# The proofs that need Windows itself, commit a583f9f

2026-12-26, on the PC: Windows 11 build 26300, WSL2 kernel 6.6.87.2, the distro `Ubuntu` (Ubuntu 24.04.3; the guide calls it `Ubuntu-24.04`), user `<user>`, the code in `~/Aura` on the `windows` branch. Claude Code ran these from Windows PowerShell 5.1, not from inside the distro. Scratch folders and the memory store only.

Each step of `docs/windows-pc-setup.md` section 5 is below with what was done and what was seen. Nothing counts until the user has looked at it.

| Step | Result |
|---|---|
| 1. The device number across a restart | Done. **It changed: 2112 before, 2096 after** |
| 2. The loopback port | Done from the PC, and from the user's phone: no answer there |
| 3. The token on standard input with interop off | Done, with interop and automount off, and before that with them on |
| 4. The server's lifetime | Done, by killing the process that held the pipe. Whether WSL then stops the distro: not settled |
| 5. An edit from Windows | Done with Notepad and two PowerShell writers. Other editors: not done |
| 6. The hardened containers | Done under rootless Docker, at the next commit: `proofs/1baa819/by-hand.md` |

The repository is public, so in these logs the PC's host name, the WSL user's name and the disk's UUID are replaced by placeholders (2026-12-26, after a review). Nothing else in them was changed.

## 1. The device number across a restart: it changed

| When | `stat -c %d ~` | The disk |
|---|---|---|
| Before any restart (`device-number.log`) | 2112 | `/dev/sde` |
| After the user's `wsl --shutdown` | 2096 | `/dev/sdd` |
| After two more shutdowns (step 3) | 2096, both times | `/dev/sdd` |

The disk is the same one each time: ext4, UUID <the disk's UUID>, and the home folder's inode is 688 throughout. Only the place it was attached at moved, and the number with it.

So the device number is not the same across WSL restarts, and it stays out of the first-seen record's key, as it is now. The likely cause was not tested: Docker Desktop's distro was running before the first shutdown and stopped after it, which would change how many disks are attached and in what order.

## 2. The loopback port

The server was started with `AURA_SERVER_TOKEN=$(head -c 32 /dev/urandom | base64) scripts/pc-server-scratch.sh` and printed `AURA_READY port=35873`.

- Inside the distro, `ss -ltnp` showed it listening on `127.0.0.1:35873` only.
- From PowerShell, `curl.exe -i http://127.0.0.1:35873/v1/status` answered at once: `401 Unauthorized`, `{"error":"Missing or invalid token."}`.
- The same request with `Host: evil.example` got `421 Misdirected Request`, `{"error":"Requests must be addressed to 127.0.0.1."}`. The Host check passes for the forwarded port and refuses another name.
- From the PC to its own Wi-Fi address, `http://<the PC's Wi-Fi address>:35873/`: no connection (curl exit 7).
- From Windows to the distro's own address, `http://<the distro's address>:35873/`: no connection (curl exit 7).

WSL's networking here is the default (NAT) with `localhostForwarding=true` in `.wslconfig`.

From another device: the server was started again the same way (`AURA_READY port=52921`). The user opened `http://<the PC's Wi-Fi address>:52921/` on a phone and reported that nothing happened: the page didn't load. Straight after that report, the server still answered 401 on the PC's loopback, so it was up while the phone tried. The user confirmed afterwards that the phone was on the same Wi-Fi network.

## 3. The token on standard input

Done twice: first with interop and automount on, then with both off, as the guide asks.

**The guide's command doesn't work in Windows PowerShell 5.1.** `& { "token"; Start-Sleep 600 } | wsl ...` hands the native command nothing until the block has ended. A line piped that way with a 15-second sleep was read in the distro 15 seconds later, at the moment the pipe closed. The server would wait ten minutes for its token and then stop. The line also arrives ending in a carriage return (`0d`).

What was run instead does what the app will do: a PowerShell script started `wsl.exe -d Ubuntu -- bash -lc "~/Aura/scripts/pc-server-scratch.sh"` as a .NET process with its standard input redirected, wrote the token and a line feed at once, and kept the pipe open. The script is `token-holder.ps1`, beside this file.

With interop and automount on:

- The server printed `AURA_READY port=43875` about four seconds after the start.
- `/v1/status` with the token as a bearer: 200. Without it: 401.
- It was still running 90 seconds later, when step 4 ended it.

The same pipe made inside the distro (`{ echo token; sleep 25; } | scripts/pc-server-scratch.sh`) also printed the ready line.

With interop and automount off (the user's go, 2026-12-26). `[interop]` `enabled=false` and `appendWindowsPath=false`, and `[automount]` `enabled=false`, were added to `/etc/wsl.conf`, then `wsl --shutdown`. After the restart `/mnt/c` was an empty folder, `cmd.exe` was not found, there was no `WSLInterop` entry in `binfmt_misc`, and no Windows folder was on the path.

- Started 16:32:11. The server printed `AURA_READY port=44735` about four seconds later.
- `/v1/status` with the token: 200. Without it: 401.
- At 16:41:58, nine minutes and three quarters on, it was still running and still answered 200. Step 4 then ended it.

Afterwards `/etc/wsl.conf` was put back from the copy kept before the change, WSL was shut down once more, and `/mnt/c` and `cmd.exe` were there again.

## 4. The server's lifetime

With step 3's server up, `pgrep -f aura-server` in the distro printed two numbers (57426 and 57440).

The process holding the pipe was then killed by itself (`Stop-Process -Force` on the PowerShell that held it; the `wsl.exe` it had started was left alone). That stands in for closing the window, and is what a crash of the app looks like.

- One second later `pgrep -f aura-server` printed nothing.
- Nothing was listening on port 43875.
- The `wsl.exe` had exited by itself.

The same was done again with interop and automount off, on the server that had run for nearly ten minutes (two processes, 838 and 852): gone one second after the holder was killed, nothing listening on port 44735, and the `wsl.exe` exited by itself.

**Not settled:** whether WSL shuts the distro down afterwards and not before (the second half of `lifetime` in `[prove_on_the_pc]`). Not before: the distro ran for as long as the server did. Afterwards: `wsl -l -v` still showed the distro as Running 90 seconds after the server stopped, with interop off and nothing else started in it by this session. It was not watched for longer, and what kept it up was not looked into (the distro runs systemd).

## 5. An edit from Windows

`scripts/pc-outside-edit.sh before`, an edit from Windows through `\\wsl$\Ubuntu\home\<user>\aura-scratch\outside-edit\Vault`, then `after`. Three times, with three writers; every run is in `outside-edit.log`.

| Writer, from Windows | What it did to the file | A hold's line | Result |
|---|---|---|---|
| PowerShell `Add-Content` | The same file, edited in place; the record still names it | Where the note began | PASS |
| A new file written beside it, then `Move-Item -Force` over the note | Another file in its place; the record doesn't name it | 0 | PASS |

| Notepad, by the user: a line added and saved | The same file, edited in place; the record still names it | Where the note began | PASS |

Notepad on this PC (Windows 11 build 26300) saves in place through `\\wsl$`: the note kept its inode and creation time (759072, began 1798327580945233133).

**Not done:** any other editor the user uses (VS Code, Obsidian).

## 6. The hardened containers

Done after these logs were committed, so it is under the next commit: `proofs/1baa819/by-hand.md`. The sandbox's ten tests against real containers pass under rootless Docker in a distro of its own. Web reading is not proved by any of them.

## Also seen

- `scripts/pc-proofs.sh` passed all ten checks. The suite: 6,979 passed, 51 skipped, 65 deselected, in 33 minutes 41 seconds (`summary.txt`, `suite.log`).
- `uv run aura` from a checkout on the Windows side (`C:\...`) fails at `import readline`. That is expected: the server's code is for macOS and Linux (eleven modules import `fcntl`), and on the PC it runs in the distro.
