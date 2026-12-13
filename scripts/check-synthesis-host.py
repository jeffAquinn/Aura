"""Phase 0 macOS rehearsal on disposable files only. Never run a publisher or contact GitHub."""

import subprocess
import tempfile
from pathlib import Path


def trial(root):
    public = root / "public"
    public.mkdir()
    sample = public / "sample"
    sample.write_text("synthetic test payload\n")
    private = [root / name for name in ("Vault", "Synthesis", "unrelated-credentials")]
    for folder in private:
        folder.mkdir()
        (folder / "marker").write_text("synthetic marker\n")
    alias = public / "alias"
    alias.symlink_to(private[0] / "marker")
    destination = public / "frozen"
    environment = {"HOME": str(public), "PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    denied = " ".join(f'(subpath "{p}")' for p in private)
    profile = f"""(version 1)
    (allow default)
    (deny network*)
    (deny file-write* (subpath "{root}"))
    (deny file-read* {denied})"""
    prefix = ["/usr/bin/sandbox-exec", "-p", profile]

    def run(command, restricted, expected):
        result = subprocess.run(
            (prefix if restricted else []) + command,
            env=environment,
            cwd=public,
            check=False,
            capture_output=True,
            timeout=10,
        )
        if expected is None:
            if (
                result.returncode != 1
                or b"Operation not permitted" not in result.stderr
                or result.stdout
            ):
                raise RuntimeError(
                    f"Expected macOS denial for {command}, got {result.returncode}"
                )
        elif result.returncode or result.stdout != expected:
            raise RuntimeError(f"Control failed for {command}: {result.stderr!r}")

    paths = [p / "marker" for p in private] + [alias]
    for path in paths:
        run(["/bin/cat", str(path)], False, b"synthetic marker\n")
    run(["/usr/bin/touch", str(destination)], False, b"")
    destination.unlink()
    for attempt in (1, 2):
        run(["/bin/cat", str(sample)], True, b"synthetic test payload\n")
        for path in paths:
            run(["/bin/cat", str(path)], True, None)
        run(["/usr/bin/touch", str(destination)], True, None)
        if destination.exists():
            raise RuntimeError("unexpected write")
        print(
            f"Launch set {attempt}: public read OK, 4 private reads and 1 write denied"
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(
        prefix="synthesis-host-", dir="/private/tmp"
    ) as temp:
        trial(Path(temp).resolve())
