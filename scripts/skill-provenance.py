"""Check that one skill was reviewed, audited, approved, deployed and shipped as the same content (ticket
T1c of best-practices-tickets.md). Read-only: it runs no skill code and changes nothing.

    uv run python scripts/skill-provenance.py best_practices --reviewed <digest>
    uv run python scripts/skill-provenance.py best_practices --reviewed <digest> --commit origin/main
    uv run python scripts/skill-provenance.py --digest skills/best_practices    # the digest of a folder

<digest> is the whole content digest the architect's review passed. With --commit, that commit must also
hold the same skill, be what origin/main is on the remote now, and be one scripts/verify.sh passed on.
Exit 0 only when every condition holds; each one that doesn't is named. Exit 2 when it can't be asked.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

from aura.audit import AuditLog
from aura.config import Settings
from aura.governor import evidence
from aura.skills import SkillError, load_manifest, read_skill

REPO = Path(__file__).resolve().parent.parent
DIGEST = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[a-z][a-z0-9_]{1,39}")


def git(repo: Path, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False, timeout=120)
    if done.returncode != 0:
        raise OSError(done.stderr.decode("utf-8", "replace").strip()[:200] or "git failed")
    return done.stdout


def digest_of(folder: Path, live: bool = False) -> str:
    """A skill folder's digest. ValueError where it would prove nothing: a __pycache__, which it passes
    over and Python would load from, or a NUL byte (evidence.digest). A `live` skill is read as Aura reads it
    to run it: Finder's .DS_Store is in no copy that runs."""
    if any("__pycache__" in path.relative_to(folder).parts for path in folder.rglob("*")):
        raise ValueError("it holds a __pycache__, which the digest doesn't cover and Python could load")
    found, exact = read_skill(folder).digest() if live else evidence.digest(folder)[:2]
    if not exact:
        raise ValueError("it holds NUL bytes, a link or too much, so its digest proves nothing")
    return found


def audited(entries: list[dict[str, Any]], name: str, reviewed: str, folder: Path) -> tuple[list[str], str]:
    """What is wrong with the newest audit of the reviewed content, and that audit's task."""
    audits = [e for e in entries if e.get("event") == "skill_audited" and e.get("skill") == name]
    mine = [e for e in audits if e.get("digest") == reviewed]
    if not mine:
        return ["no audit recorded this digest" + (" (the newest audit was of other content)" if audits else "")], ""
    entry, problems = mine[-1], []
    # A draft rejected for a link or its size names no content, and can't be this content: that has a digest.
    if any(e.get("blocked") is not False and not e.get("digest") and e.get("digest_missing") not in ("link", "size")
           for e in audits[audits.index(entry) + 1:]):
        problems.append("a newer audit of this skill was blocked, and names no content")
    if any(e.get("digest_first") == reviewed for e in audits[audits.index(entry) + 1:]):
        problems.append("a newer audit began with this content and was stopped, because its files changed while it ran")
    if entry.get("digest_exact") is not True:
        problems.append("the audited files held NUL bytes or a __pycache__, or weren't checked for them")
    if entry.get("blocked") is not False:
        problems.append("the audit was blocked")

    def count(key: str) -> int:
        value = entry.get(key)
        return value if type(value) is int else -1
    if count("tests_passed") < 1 or count("tests_failed") != 0:
        problems.append("the audit's skill tests didn't all pass")
    if count("suite_exit") != 0 or count("suite_passed") < 1 or count("suite_failed") != 0:
        problems.append("Aura's suite didn't run and pass in the audit")
    try:
        kept = evidence.read(folder, entry)
        if kept.get("digest") != reviewed or kept.get("task") != entry.get("task"):
            problems.append("the evidence file is of another audit")
        elif wrong := evidence.contradicts(entry, kept):
            problems.append(f"the audit's evidence contradicts its log entry: {', '.join(wrong)}")
    except (OSError, ValueError, EOFError) as error:
        problems.append(f"the audit's evidence can't be read: {error}")
    return problems, str(entry.get("task") or "")


def live(settings: Settings, entries: list[dict[str, Any]], name: str, reviewed: str, task: str,
         approvals: dict[str, Any]) -> list[str]:
    problems = []
    approval = approvals.get(name)
    if not isinstance(approval, dict) or approval.get("digest") != reviewed:
        problems.append("the user's approval isn't of this digest")
    elif approval.get("enabled") is not True or approval.get("flag"):
        problems.append("the skill isn't enabled, or the Continuous Audit flagged it")
    folder = settings.skills_dir / name
    try:
        load_manifest(folder)  # no links, and a skill at all
        if digest_of(folder, live=True) != reviewed:
            problems.append("the live skill's files aren't this digest")
    except (SkillError, OSError, SyntaxError, ValueError) as error:
        problems.append(f"the live skill can't be read: {error}")
    deploys = [e for e in entries if e.get("event") == "skill_deployed" and e.get("skill") == name]
    if not deploys or deploys[-1].get("verified") is not True or deploys[-1].get("task") != task:
        problems.append("the newest deploy isn't this audit's, or its live tests didn't pass")
    return problems


def shipped(repo: Path, name: str, reviewed: str, commit: str) -> list[str]:
    problems = []
    sha = git(repo, "rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}").decode().strip()
    remote = git(repo, "ls-remote", "origin", "refs/heads/main").decode().split()  # the remote itself, not our copy of it
    if not remote or remote[0] != sha:
        problems.append(f"{sha[:7]} isn't what origin/main is now")
    if not verified(repo, sha):
        problems.append(f"scripts/verify.sh has no recorded pass on {sha[:7]}")
    with tempfile.TemporaryDirectory(prefix="aura-provenance-") as scratch:
        folder = Path(scratch) / name
        folder.mkdir()
        names = set()
        spelled: dict[str, str] = {}  # each file and folder of the skill: as a Mac's disk compares it → as the commit spells it
        for row in git(repo, "ls-tree", "-r", "-z", "--full-tree", sha).decode("utf-8", "surrogateescape").split("\0"):
            if not row:
                continue
            about, path = row.split("\t", 1)
            if not path.startswith(f"skills/{name}/"):
                if folded(path).startswith(folded(f"skills/{name}") + "/"):  # a Mac's disk would merge the two
                    return [*problems, f"{sha[:7]} holds the skill's folder under another spelling: {path!a}"]
                continue
            mode, _, blob = about.split()
            rel = PurePosixPath(path).relative_to(f"skills/{name}")
            if mode not in ("100644", "100755") or ".." in rel.parts:
                return [*problems, f"{path} isn't a plain file in {sha[:7]}"]
            # By the names themselves, not by what this disk does with them: Linux's keeps both spellings, and
            # a check that asked the disk would pass there what a Mac merges (Aura's review, 2026-12-25).
            for part in (rel, *rel.parents[:-1]):  # the file, and each folder above it inside the skill
                if spelled.setdefault(folded(part.as_posix()), part.as_posix()) != part.as_posix():
                    kind = "files" if part == rel else "folders"
                    return [*problems, f"two {kind} in {sha[:7]} differ only by case: {path}"]
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            if (folder / rel).exists():
                return [*problems, f"two files in {sha[:7]} differ only by case: {path}"]
            (folder / rel).write_bytes(git(repo, "cat-file", "blob", blob))
            names.add(rel.as_posix())
        if names != {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}:
            return [*problems, f"two folders in {sha[:7]} differ only by case"]
        try:
            same = digest_of(folder) == reviewed
        except ValueError as error:
            return [*problems, f"the skill in {sha[:7]} can't be compared: {error}"]
        if not same:
            problems.append(f"the skill in {sha[:7]} isn't this digest")
    return problems


def folded(path: str) -> str:
    """A path as a Mac's disk compares it: letter case and accent encoding don't tell two names apart."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", path).casefold())


def verified(repo: Path, sha: str) -> bool:
    return subprocess.run([str(repo / "scripts" / "verify-stamp.sh"), "check", sha], capture_output=True,
                          check=False, timeout=60).returncode == 0


def check(settings: Settings, repo: Path, name: str, reviewed: str, commit: str | None) -> list[str]:
    entries: list[dict[str, Any]] = []
    chain = AuditLog(settings.audit_log).verify(entries.append)
    problems = [] if chain["intact"] else [f"the audit log's chain is broken: {chain['broken_at']['why']}"]
    wrong, task = audited(entries, name, reviewed, settings.audit_log.parent / evidence.FOLDER)
    try:
        approvals = json.loads((settings.data_dir / "skills.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        approvals = {}
    problems += wrong + live(settings, entries, name, reviewed, task, approvals if isinstance(approvals, dict) else {})
    if commit is not None:
        problems += shipped(repo, name, reviewed, commit)
    return problems


def main(argv: list[str] | None = None, settings: Settings | None = None, repo: Path = REPO) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", nargs="?", help="the skill, such as best_practices")
    parser.add_argument("--reviewed", metavar="DIGEST", help="the whole content digest the review passed")
    parser.add_argument("--commit", help="also check this shipped commit, such as origin/main")
    parser.add_argument("--digest", type=Path, metavar="FOLDER", help="print a skill folder's digest and stop")
    args = parser.parse_args(argv)
    if args.digest is not None and (args.name or args.reviewed or args.commit):
        parser.error("--digest only prints a folder's digest: use it on its own")
    if args.digest is not None:
        try:
            source = args.digest.resolve()
            load_manifest(source)
            if loose := [p.name for p in source.rglob("*.pyc") if "__pycache__" not in p.parts]:
                raise ValueError(f"{loose[0]} is bytecode, which the audit would stage: remove it first")
            with tempfile.TemporaryDirectory(prefix="aura-provenance-") as scratch:  # the files an audit stages
                staged = Path(scratch) / source.name
                shutil.copytree(source, staged, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
                print(digest_of(staged))
        except (SkillError, OSError, SyntaxError, ValueError) as error:
            print(f"skill-provenance: {error}", file=sys.stderr)
            return 2
        return 0
    if not NAME.fullmatch(args.name or "") or not DIGEST.fullmatch(args.reviewed or ""):
        parser.error("give a skill's name and --reviewed with its whole 64-character digest")
    try:
        problems = check(settings or Settings.from_env(), repo, args.name, args.reviewed, args.commit)
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"skill-provenance: couldn't check {args.name}: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"{args.name}: {problem}")
    if not problems:
        print(f"{args.name}: reviewed, audited, approved and live content are all {args.reviewed[:12]}"
              + (f", and so is {args.commit}" if args.commit else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
