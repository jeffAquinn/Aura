"""The image a plan's approved packages are installed in (create-full-cycle-2026-12-09.md, N4).

The approval covers a recipe: the exact base image (by its ID), the platform, and each package's file by its
hash. The image is made from that and nothing else. Aura fetches each file itself and compares its hash, then a
container of the base image with no network installs those files, and Docker lists everything the install
changed. Only new files in the packages folder and new commands may be there: if a file of the base image
changed, no image is saved. The image's tag and label carry the recipe's digest, so every container of the
goal can be shown to run on what was approved.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

import httpx

from aura.developer.container import COMMANDS, PYTHON_VERSION, already_there
from aura.governor.module_audit import HOOKS, contents, fetch_file
from aura.tools.sandbox import SandboxUnavailable

REPOSITORY = "aura-dev-needs"
LABEL = "local.aura.needs"
SITE = PurePosixPath(f"/usr/local/lib/python{'.'.join(map(str, PYTHON_VERSION))}/dist-packages")
BIN = PurePosixPath("/usr/local/bin")
PARENTS = {str(p) for p in (SITE, *SITE.parents, BIN) if p != PurePosixPath("/")}  # adding a file marks these changed
FIELDS = ("name", "version", "file", "url", "sha256")
PIP_NOTES = ("INSTALLER", "RECORD", "REQUESTED")
INSTALL_TIMEOUT = 600
KEEP = timedelta(days=30)

Docker = Callable[..., "subprocess.CompletedProcess[str]"]


def run_docker(docker: str) -> Docker:
    """The docker command, each call bounded."""
    def call(*args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run([docker, *args], capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as error:
            raise SandboxUnavailable("Docker didn't answer in time. Restart Docker Desktop and try again.") from error
    return call


def recipe(packages: list[dict[str, Any]], base: str, platform: str) -> dict[str, Any]:
    """What the approval covers of the image, as plan.json keeps it."""
    files = sorted(({field: str(p[field]) for field in FIELDS} for p in packages), key=lambda f: f["name"])
    return {"base": base, "platform": platform, "python": ".".join(map(str, PYTHON_VERSION)), "files": files}


def digest(wanted: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(wanted, sort_keys=True).encode("ascii")).hexdigest()


def tag(wanted: dict[str, Any]) -> str:
    return f"{REPOSITORY}:{digest(wanted)[:32]}"


def base_of(docker: Docker, image: str) -> tuple[str, str]:
    """An image's ID and platform, as Docker has it now."""
    seen = docker("image", "inspect", image, "--format", "{{.Id}} {{.Os}}/{{.Architecture}}")
    found = re.fullmatch(r"(sha256:[0-9a-f]{64}) (\S+)", seen.stdout.strip())
    if seen.returncode != 0 or found is None:
        raise SandboxUnavailable("Create's own image can't be read, so nothing can be added to it.")
    return found[1], found[2]


def fetch(package: dict[str, Any]) -> bytes:
    """The approved file, from the package index's own file host. `build` compares its hash."""
    try:
        data = fetch_file(package["url"])
    except (httpx.HTTPError, ValueError) as error:
        raise SandboxUnavailable(f"The file of {package['name']} couldn't be fetched ({type(error).__name__}). "
                                 "Check the connection and try again.") from error
    return data


def retire(docker: Docker, in_use: set[str], now: datetime | None = None) -> None:
    """Remove the old images that no goal names any more. Best effort: the next approval tries again."""
    with contextlib.suppress(SandboxUnavailable, OSError):
        _retire(docker, in_use, now or datetime.now(UTC))


def _retire(docker: Docker, in_use: set[str], now: datetime) -> None:
    listed = docker("image", "ls", REPOSITORY, "--format", "{{.Repository}}:{{.Tag}}\t{{.CreatedAt}}")
    for line in listed.stdout.splitlines():
        name, _, created = line.partition("\t")
        try:
            made = datetime.strptime(" ".join(created.split()[:3]), "%Y-%m-%d %H:%M:%S %z")
        except ValueError:
            continue
        if name not in in_use and re.fullmatch(rf"{REPOSITORY}:[0-9a-f]{{32}}", name) and made < now - KEEP:
            docker("image", "rm", name)


def build(wanted: dict[str, Any], docker: Docker, fetch: Callable[[dict[str, Any]], bytes], scratch: Path) -> tuple[str, bool]:
    """The ID of the image made from `wanted`, and whether it was built now. Raises SandboxUnavailable."""
    made = docker("image", "inspect", tag(wanted), "--format", f'{{{{.Id}}}} {{{{index .Config.Labels "{LABEL}"}}}}')
    if made.returncode == 0 and (found := made.stdout.split())[1:] == [digest(wanted)]:
        return found[0], False
    if base_of(docker, wanted["base"]) != (wanted["base"], wanted["platform"]):
        raise SandboxUnavailable("Create's own image changed since the packages were approved. Ask Trinity for the plan again.")
    staged = Path(tempfile.mkdtemp(prefix="needs-", dir=scratch))
    name = f"aura-dev-needs-{uuid.uuid4().hex[:8]}"  # a prefix Aura's shutdown sweeps
    try:
        must: set[str] = set()
        may: set[str] = set()
        for package in wanted["files"]:
            data = fetch(package)
            if hashlib.sha256(data).hexdigest() != package["sha256"]:
                raise SandboxUnavailable(f"The file that came for {package['name']} isn't the one you approved.")
            (staged / PurePosixPath(package["file"]).name).write_bytes(data)
            files, beside = placed(data)
            must, may = must | files, may | files | beside
        (staged / "pins.txt").write_text("".join(
            f"{p['name']}=={p['version']} --hash=sha256:{p['sha256']}\n" for p in wanted["files"]), encoding="utf-8")
        staged.chmod(0o755)
        # pip unpacks the files: no code of a package runs, and there is no network for anything to reach.
        done = docker("run", "--name", name, "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                      "--memory", "2g", "--cpus", "2", "--pids-limit", "256", "--user", "0", "--tmpfs", "/tmp:rw,size=512m",
                      "-w", "/", "-v", f"{staged}:/wheels:ro", "--entrypoint", "pip", wanted["base"],
                      "install", "--no-cache-dir", "--break-system-packages", "--no-index", "--no-deps", "--no-compile",
                      "--only-binary=:all:", "--require-hashes", "--find-links", "/wheels", "-r", "/wheels/pins.txt",
                      timeout=INSTALL_TIMEOUT)  # fmt: skip
        if done.returncode != 0:
            raise SandboxUnavailable(f"The approved packages couldn't be installed: {done.stderr.strip()[-400:]}")
        changed = docker("diff", name)
        if changed.returncode != 0:
            raise SandboxUnavailable("Docker couldn't list what the install changed, so no image was made.")
        lines = changed.stdout.splitlines()
        if wrong := [line for line in lines if not allowed(line, may)]:
            raise SandboxUnavailable(f"The install changed more than it may ({'; '.join(wrong[:3])[:200]}), so no image was made.")
        if missing := sorted(must - {line[2:] for line in lines if line.startswith("A ")}):  # pip's word isn't enough
            raise SandboxUnavailable(f"The install left out part of what you approved ({'; '.join(missing[:3])[:200]}), so no image was made.")
        saved = docker("commit", "--change", "USER 1000", "--change", "WORKDIR /work", "--change",
                       'ENTRYPOINT ["docker-entrypoint.sh"]', "--change", 'CMD ["node"]', "--change",
                       f"LABEL {LABEL}={digest(wanted)}", name, tag(wanted), timeout=INSTALL_TIMEOUT)  # fmt: skip
        if saved.returncode != 0 or not re.fullmatch(r"sha256:[0-9a-f]{64}", saved.stdout.strip()):
            raise SandboxUnavailable(f"The image with the approved packages couldn't be saved: {saved.stderr.strip()[-300:]}")
        return saved.stdout.strip(), True
    finally:
        with contextlib.suppress(SandboxUnavailable, OSError):  # the image is saved, or the real reason is on its way
            docker("rm", "-f", name)
        shutil.rmtree(staged, ignore_errors=True)


def placed(data: bytes) -> tuple[set[str], set[str]]:
    """What installing an approved file must add to the image: each file Aura read in it and each command it
    declares. And what may come with them: their folders, and the notes pip leaves beside its description."""
    files, commands = contents(data)
    notes = {f"{top}/{note}" for top in {f.split("/")[0] for f in files} if top.endswith(".dist-info") for note in PIP_NOTES}
    folders = {str(folder) for f in files for folder in PurePosixPath(f).parents if folder != PurePosixPath(".")}
    return {str(SITE / f) for f in files} | {str(BIN / c) for c in commands}, {str(SITE / f) for f in notes | folders}


def allowed(line: str, may: set[str]) -> bool:
    """One line of `docker diff` after an install: something an approved package brings, or a folder marked
    changed because of it. Never a start-up hook, or a name that is the base image's own."""
    kind, _, path = line.partition(" ")
    if kind == "C":
        return path in PARENTS
    if kind != "A":
        return False
    if path == "/wheels":  # where the files were mounted: an empty folder
        return True
    place = PurePosixPath(path)
    if path not in may or ".." in place.parts:
        return False
    if place.parent == BIN:  # /usr/local/bin comes before the system's own commands
        return place.name.lower() not in COMMANDS
    top = place.relative_to(SITE).parts[0]  # this folder comes before the system's own packages
    return not place.name.lower().endswith(".pth") and top.lower().split(".")[0] not in HOOKS and not already_there(top)
