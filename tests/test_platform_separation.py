"""One repository, two platforms: what belongs to the Mac, what to Windows, and what both share.

`docs/platforms.toml` assigns every top-level path. These tests fail when a path is unassigned or
assigned twice, when a platform's build files or workflows name the other platform's paths, when
the line-ending rules are missing, and when the README or `docs/repo-policy.md` stops showing the
two platforms apart. They can't check that a file placed under a platform truly belongs there:
that was read by a reviewer (2026-12-31).
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAP = tomllib.loads((ROOT / "docs/platforms.toml").read_text())
PLATFORMS = ("mac", "windows")
SECTIONS = ("shared", *PLATFORMS)


def _plain(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def _files() -> list[str]:
    """Every file of the checkout: git's list where there is one, the folder itself where not.

    The Linux suite runs on a copy with no `.git` (scripts/verify-linux.sh), holding only what
    git would list, so both answers are the same files.
    """
    if (ROOT / ".git").exists():
        listed = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard", "-z"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode()
        return [name for name in listed.split("\0") if name and _plain(ROOT / name)]
    return [str(path.relative_to(ROOT)) for path in ROOT.rglob("*") if _plain(path)]


FILES = _files()


def _paths(section: str) -> list[str]:
    return list(MAP[section]["paths"])


def _under(file: str, path: str) -> bool:
    """Whether a file is the path, is inside it, or fits it as a pattern (`scripts/pc-*.sh`)."""
    return file == path or file.startswith(path + "/") or ("*" in path and fnmatch.fnmatchcase(file, path))


def _owner(file: str) -> str:
    """The section a file belongs to: the longest path that holds it wins."""
    held = [(len(path), section) for section in SECTIONS for path in _paths(section) if _under(file, path)]
    return max(held)[1] if held else ""


def _build_files(platform: str) -> list[str]:
    return [file for file in FILES
            if any(fnmatch.fnmatchcase(file, pattern) for pattern in MAP[platform]["build"])]


def _code(text: str) -> str:
    """A build file's text as its tools read it: no comments, and one kind of slash."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    lines = [line for line in text.splitlines() if not line.lstrip().startswith(("#", "//"))]
    return "\n".join(lines).replace("\\", "/")


# What may stand before a path of the repository: the start of a word, or the root it is under.
_BEFORE = r"(?:^|[\s\"'=(:,;\[]|\$ROOT/|\$\{ROOT\}/|\.\./|\./|\}\}/)"


def _names(text: str, path: str) -> bool:
    """Whether a build file names a path of the repository: whole, never as part of a longer name.

    A pattern (`scripts/pc-*.sh`) is named by any name that fits it and by the pattern as written.
    Comments don't count: `app` is also an English word, and a comment may point at the other side.
    """
    body = re.escape(path).replace(r"\*", r"[\w.*-]*")
    return re.search(_BEFORE + body + r"(?![\w-])(?!\.\w)", _code(text), re.MULTILINE) is not None


def test_every_section_says_what_it_is():
    for section in SECTIONS:
        assert MAP[section]["what"].strip(), section
    for platform in PLATFORMS:
        assert MAP[platform]["tag_prefix"] == f"{platform}-v"


def test_no_path_is_assigned_twice():
    seen: dict[str, str] = {}
    for section in SECTIONS:
        for path in _paths(section):
            assert path not in seen, f"{path} is under {seen.get(path)} and {section}"
            seen[path] = section


def test_every_top_level_path_is_assigned():
    assigned = {path for section in SECTIONS for path in _paths(section) if "/" not in path}
    unassigned = sorted({file.split("/")[0] for file in FILES} - assigned)
    assert not unassigned, f"add to docs/platforms.toml: {unassigned}"


def test_a_path_inside_a_folder_is_carved_out_of_a_shared_one():
    shared = [path for path in _paths("shared") if "/" not in path]
    for platform in PLATFORMS:
        for path in _paths(platform):
            if "/" in path:
                assert path.split("/")[0] in shared, f"{path}: its folder isn't a shared one"


def test_every_named_path_exists():
    for section in SECTIONS:
        absent_allowed = set(MAP[section].get("work_branch_only", []))
        for path in _paths(section):
            if path in absent_allowed:
                continue
            assert any(_under(file, path) for file in FILES), f"{section}: {path} isn't in the repository"
        assert absent_allowed <= set(_paths(section)), section


def test_every_workflow_is_placed_by_name():
    # `.github` is shared, so a workflow nobody listed would count as shared and could build one
    # platform from the other's paths unseen. Each is listed, so a new one is placed on purpose.
    listed = {path for section in SECTIONS for path in _paths(section)}
    workflows = [file for file in FILES if file.startswith(".github/workflows/")]
    assert workflows
    for file in workflows:
        assert file in listed, f"add {file} to a section of docs/platforms.toml"


@pytest.mark.parametrize("platform", PLATFORMS)
def test_build_files_exist_and_are_the_platforms_own(platform):
    for pattern in MAP[platform]["build"]:
        assert any(fnmatch.fnmatchcase(file, pattern) for file in FILES), f"{platform}: nothing fits {pattern}"
    for file in _build_files(platform):
        assert _owner(file) == platform, f"{file} is a {platform} build file outside its paths"


def test_every_project_file_under_windows_is_a_build_file():
    # A pattern's `*` crosses folders here, so a project added at any depth is read.
    kinds = (".csproj", ".props", ".targets", ".slnx")
    builds = set(_build_files("windows"))
    for file in FILES:
        if file.startswith("windows/") and file.endswith(kinds):
            assert file in builds, f"{file} is in no build pattern of docs/platforms.toml"


@pytest.mark.parametrize("platform", PLATFORMS)
def test_a_platforms_build_files_and_workflows_never_name_the_other_platform(platform):
    (other,) = (name for name in PLATFORMS if name != platform)
    read = _build_files(platform)
    read += [file for file in FILES if file.startswith(".github/workflows/") and _owner(file) == platform]
    for file in read:
        text = (ROOT / file).read_text()
        for path in _paths(other):
            assert not _names(text, path), f"{file} ({platform}) names {path} ({other})"


@pytest.mark.parametrize("text, path", [
    ("cd windows && dotnet test", "windows"),
    ("    working-directory: windows", "windows"),
    ("swift build --package-path app", "app"),
    ("dotnet build windows", "windows"),
    ("tar -C windows -cf out.tar .", "windows"),
    ('path: "windows/Aura.Core"', "windows"),
    ('cp -R "$ROOT/windows" "$APP/Contents/Resources"', "windows"),
    ('cd "$ROOT/windows"', "windows"),
    ('<Compile Include="..\\..\\app\\Sources\\AuraKit\\Protocol.swift" />', "app"),
    ("include ../app/Sources", "app"),
    ("$ROOT/scripts/build-app.sh", "scripts/build-app.sh"),
    ("sh scripts/pc-proofs.sh", "scripts/pc-*.sh"),
    ("cp docs/windows-*.md out/", "docs/windows-*.md"),
])
def test_a_named_path_is_seen(text, path):
    assert _names(text, path)


@pytest.mark.parametrize("text, path", [
    ("runs-on: windows-latest", "windows"),
    ("<!-- The Windows app's link to its server -->\n<Project />", "app"),
    ("# builds the app\nswift build", "app"),
    ("cd application", "app"),
    ("src/aura/app_pipe.py", "app"),
    ("docs/windows-design.md", "windows"),
    ("scripts/build-app.sh.bak", "scripts/build-app.sh"),
    ("sh scripts/pc.sh", "scripts/pc-*.sh"),
])
def test_a_longer_name_or_a_comment_is_not_a_named_path(text, path):
    assert not _names(text, path)


def test_a_release_workflow_belongs_to_one_platform():
    # A shared workflow isn't read for the other platform's paths, so a release may not be one.
    for file in FILES:
        if file.startswith(".github/workflows/") and "release" in Path(file).name:
            assert _owner(file) in PLATFORMS, f"{file}: list it under [mac] or [windows]"


def test_line_endings_are_pinned():
    rules = [line.split() for line in (ROOT / ".gitattributes").read_text().splitlines()
             if line.strip() and not line.startswith("#")]
    by_pattern = {rule[0]: rule[1:] for rule in rules}
    assert by_pattern["*"] == ["text=auto", "eol=lf"]
    # Kept byte for byte: outside code as it was fetched, and the PC's proofs as they were written.
    assert by_pattern["app/Vendor/**"] == ["-text"]
    assert by_pattern["proofs/**"] == ["-text"]


def test_no_file_of_ours_is_stored_with_windows_line_endings():
    kept = ("app/Vendor/", "proofs/")
    for file in FILES:
        if file.startswith(kept):
            continue
        data = (ROOT / file).read_bytes()
        if b"\0" in data[:8000]:
            continue  # not text
        assert b"\r\n" not in data, f"{file} has Windows line endings"


def _headings(text: str) -> list[str]:
    return [line.lstrip("#").strip() for line in text.splitlines() if line.startswith("#")]


def test_the_readme_shows_each_platform_apart():
    readme = (ROOT / "README.md").read_text()
    headings = _headings(readme)
    for platform in PLATFORMS:
        title = MAP[platform]["title"]
        assert title in headings, f"README.md has no heading '{title}'"
    mac = readme.split(f"### {MAP['mac']['title']}")[1].split("\n#")[0]
    windows = readme.split(f"### {MAP['windows']['title']}")[1].split("\n#")[0]
    assert "`app/`" in mac and "`windows/`" in windows
    assert "docs/repo-policy.md" in readme


def test_the_policy_names_what_the_map_holds():
    policy = (ROOT / "docs/repo-policy.md").read_text()
    assert "docs/platforms.toml" in policy
    for platform in PLATFORMS:
        assert MAP[platform]["title"] in policy
        assert f"`{MAP[platform]['tag_prefix']}" in policy  # as `mac-v1.0.0`
    for branch in ("`main`", "`windows`"):
        assert branch in policy
