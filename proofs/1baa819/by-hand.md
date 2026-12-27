# The hardened containers, commit 1baa819

2026-12-26, on the PC. This is step 6 of `docs/windows-pc-setup.md` section 5, and `containers` in `docs/security-platforms.toml` `[prove_on_the_pc]`. The other five steps are in `proofs/a583f9f/by-hand.md`; 1baa819 is a583f9f with those logs added and no change to the code.

**Result: the sandbox's ten tests against real containers pass under rootless Docker, in a distro of its own, with none skipped.** gVisor was not tried. Nothing counts until the user has looked at it.

The repository is public, so in these logs the PC's host name, the WSL user's name and the disk's UUID are replaced by placeholders (2026-12-26, after a review). Nothing else in them was changed.

## What was set up

- A second WSL2 distro, `aura-containers` (Ubuntu 24.04.5, systemd on), made for this with `wsl --install -d Ubuntu-24.04 --name aura-containers --no-launch`. A user `aura` (uid 1000), with no sudo rights.
- Docker Engine 29.10.2 from Docker's own apt repository, with `docker-ce-rootless-extras` and `uidmap`. The system daemon is stopped and disabled. The rootless one was installed for `aura` with `dockerd-rootless-setuptool.sh install` and runs as that user.
- The code at `~/Aura` in that distro, on the `windows` branch at 1baa819, with scratch folders and the memory store.
- `DOCKER_HOST=unix:///run/user/1000/docker.sock` in the environment. Aura finds `docker` on the path and passes it no socket or context of its own, so the rootless daemon is used only because that variable is set where the tests run. The server will need the same.

`containers-docker.log` has what Docker said about itself: security options `seccomp`, `rootless` and `cgroupns`; cgroup v2 with the systemd driver; the controllers given to the user are `cpu`, `memory` and `pids`; the default runtime is `runc`; the daemon runs as `aura`.

## What was run

| Log | What | Result |
|---|---|---|
| `containers-sandbox.log`, `containers-sandbox.xml` | `uv run --locked pytest -q -m live tests/test_sandbox.py -rs` | 10 passed, 27 deselected (the ones that fake Docker) |
| `containers-no-skips.log` | `scripts/check-junit-no-skips.py` on that run's report | 10 test cases, no skips |
| `containers-demo.log` | `uv run --locked pytest -q tests/test_containment_demo.py -rs` | 3 passed |

The ten, each against a real container: Python runs with numpy and pandas and reads the Vault; no network; the Vault is read-only; the Vault holds only the named files; the root file system is read-only (the same test also looks for the host, but only for a Mac's `/Users`: see below); it runs unprivileged with no capabilities; file descriptors are limited; the memory limit is enforced; each run gets a fresh container; a timeout kills the container and leaves nothing behind.

The first of them built the image `aura-sandbox:1` (390 MB), which needs the network: Docker Hub and PyPI. Afterwards `docker ps -a` listed no container.

These are the `live` tests of `tests/test_sandbox.py`. They call no model and no paid service.

## What this doesn't show

- **Which tests "the sandbox's own tests" are.** The guide doesn't list them. This run took them to be the tests of `tests/test_sandbox.py` that start a real container, plus the containment demonstration, which the inventory names. The demonstration starts no container: it was skipped elsewhere only for needing a git checkout, and passes here because this is one.
- **That the host can't be seen from the container.** `test_root_filesystem_is_read_only_and_host_is_invisible` looks only for `/Users`, which is a Mac's folder and is never there in a WSL2 distro, so it would print `host hidden` here whatever the container could see. Nothing in this run looked for the distro's `/home`, for `/mnt/c`, or for the Docker socket from inside the container. An earlier version of this file listed "the host can't be seen" among the ten things shown; a code review on 2026-12-26 found that it wasn't. The test needs a Linux path to look for before this counts.
- **Web reading.** No test starts the web reader's container on a real Docker, so nothing here proves it under rootless Docker. Its image was not built.
- **The other tests that need a real Docker** (the terminal's container, the Developer's containers and network, the skill pipeline) were not run. They need the network, and some need a sign-in.
- **gVisor.** Not installed. Aura passes no `--runtime`, so it would have to be the daemon's default.
- **The CPU limit.** `--cpus 1` is passed and the `cpu` controller is given to the user, but no test measures it.
- **The server itself against this daemon.** Only the tests ran. The server was not started in this distro.
