"""The Windows app's library (windows/Aura.Core) and the check that runs its tests (the Windows
design, section 4; phase W2, T1 and T5). The C# tests themselves run in a container
(scripts/verify-windows-core.sh) and on GitHub, not here. What is held here, in the Mac gate, is
what must not change without someone seeing it: which outside packages the projects restore, down
to the hash of each file, where they may come from, and the check itself, which is held to its
recorded form: the image, the Dockerfile, the one container run and what runs in it. A change to
any of them is made here too, in the same commit, where a reader of the diff meets it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = ROOT / "windows"
SCRIPT = (ROOT / "scripts" / "verify-windows-core.sh").read_text()
WORKFLOW = (ROOT / ".github" / "workflows" / "windows-core.yml").read_text()

SDK = "10.0.405"
# Microsoft's .NET SDK image of that version, by the digest of its index (read from mcr.microsoft.com on 2026-12-25).
DIGEST = "sha256:20ea3ff66cb468380b277c332b64cf816a385e44179a11f43fbd9385de4b0f60"

# Every package the test project restores: its version, and the hash NuGet holds its file to. Each
# was read through on 2026-12-25 before it was used (CLAUDE.md, "Scan outside code before using it"):
# all are Microsoft's, each file's signature was verified, the build hooks were read, and the files
# restored were compared byte for byte with the files read. One that is added, a version that moves
# or a hash that changes fails here until that file has been read through too and this list says so.
SCANNED = {
    "MSTest.Analyzers": ("4.5.3", "2d9suQBg9VeZ9pAStOXLz6l7Co9olPnrb6PpMBadiOZ6ggQpDkKxYXV1Z86Z/7xRij/3/QnzmBEUJ5YgtR6WeQ=="),
    "MSTest.TestAdapter": ("4.5.3", "FQuJKWlMwcrrVObQ0GcD1A0w9QRRiSlYZ1xLo9Rlt4IO2150A9aoQp1XepTsOgpMYB+UUeMgQsl+GCafzbZbEw=="),
    "MSTest.TestFramework": ("4.5.3", "i3Ghn0z+fjW65MJ+7De1j38SxdqiN17IEFZFsLOsxoMsf/TLgMoU1v9WiXJHc0Erwd3Vf/dON6a2ArAEs4P1xQ=="),
    "Microsoft.ApplicationInsights": ("2.23.0", "nWArUZTdU7iqZLycLKWe0TDms48KKGE6pONH2terYNa8REXiqixrMOkf1sk5DHGMaUTqONU2YkS4SAXBhLStgw=="),
    "Microsoft.TestPlatform.ObjectModel": ("18.10.2", "UkVMcQm9l0HT+bZ41v8gtqD6U5QedrDLT4JdNLMTIOo3tR8a6YR9lJ6U6nGz1CYIhS4FHrz/dRL2Vpy7tXjmIA=="),
    "Microsoft.Testing.Extensions.Telemetry": ("2.5.3", "5BGGnfS4MRiftGjOhq7WAJqwf6NIpR8WbHidSFzxoJLMzLwERLDPsWO56VNeuKdhmwPrSSNrlNIXiRj40AeXTQ=="),
    "Microsoft.Testing.Extensions.TrxReport.Abstractions": ("2.5.3", "Z/7g5CX3v4lk60s+QT52PS8SRiu9zNJ7KkICSAOea6UqIzDeGg6blXZO35LF1HKLwa8nITNKKRwHjEFBDBUD4g=="),
    "Microsoft.Testing.Platform": ("2.5.3", "JG78yapjF3r3GUj5UWv3m6r4L5hhdusumlhSoO+bkUakMW4kAInn4q3ulnNy1tqNLiwfumFoukdd+NVGbC3A7g=="),
    "Microsoft.Testing.Platform.MSBuild": ("2.5.3", "HmA8NReM+qPtk+CaYVT1WF24r0r0Xs1AXYItMZnjHysmv/5wtWvDamrIE8DCr/gCr4ZjptsmuV0ELoWHwY4l9w=="),
}

# Everything under windows/ that is not C# source. A project, a build file or a settings file that is
# added fails here until it is listed, since each can bring in packages or change where they come from.
NOT_SOURCE = {".gitignore", "Aura.slnx", "Directory.Build.props", "global.json", "nuget.config", "Aura.Core/Aura.Core.csproj",
              "Aura.Core/packages.lock.json", "Aura.Client/Aura.Client.csproj", "Aura.Client/packages.lock.json",
              "Aura.Core.Tests/Aura.Core.Tests.csproj", "Aura.Core.Tests/packages.lock.json",
              "Aura.App/Aura.App.csproj", "Aura.App/packages.lock.json"}  # fmt: skip
# Ways a package reaches a build without being in a lock file, or from somewhere else, or unchecked.
NEVER = ("restoresources", "restoreadditionalprojectsources", "packagedownload", "msbuild-sdks", "<sdk ", "<import", "restorelockedmode",
         "nugetaudit", "restorepackagespath", "disableimplicitnugetfallbackfolder", "<exec", "usingtask", "<target ", "<target>", "downloadfile", "<analyzer")  # fmt: skip

# The check, the workflow and every file that says how the projects are built, each held whole by the
# hash of its bytes. The tests below say what each must hold, in words a reader can follow; they can't
# rule out every other line that might be added (a second image, a mount, a step that is skipped, a build
# file imported from elsewhere), and this can. A change to one of these files changes its line here in
# the same commit (the re-check of 2026-12-25).
HELD = {
    "scripts/verify-windows-core.sh": "f71ca2dcb74f710a8edcb7082ac2aef67b60af3c162785b53b6587189d3eb1fd",
    "scripts/verify-windows-real-server.sh": "e27b8646e57bb2e65c9dc5f566d566706ac0abb6c40d6864e8099c6bb87e25e3",
    ".github/workflows/windows-core.yml": "bec713bbe39b44ec2e273f9e36a14b775b8ff7357ada410d962dfcc3c57b803f",
    "windows/.gitignore": "6c5082c7e6de3e350189c67a1aacf757485ecc26e0a3cf96683528565f3e5f12",
    "windows/Aura.slnx": "de300ec27ddbba6dedc77b5efbc4546d78cc8377b1d754ef7079f86ad19bceae",
    "windows/Directory.Build.props": "76d998b55e67a69b780d44032b2a64eb7d33c886f1564f516de4c8947547e80a",
    "windows/global.json": "f6d7a4064608b374f57a00a671aebced05c259feeb666f9ab365d7b211594308",
    "windows/nuget.config": "f16a7c749bd0ca361a8fc4b47f8ad02fcdb9f325cc4e753456f56a8917a719f3",
    "windows/Aura.Core/Aura.Core.csproj": "05c7ca5ac727b0c3a20f499b8116acc311ad56cdb94f1fa84b74fc8aec2193b0",
    "windows/Aura.Client/Aura.Client.csproj": "8fdcd790aacf4d8cf05ad05937a3a129499927d29d39be71290c3bdebc721ae8",
    "windows/Aura.Core.Tests/Aura.Core.Tests.csproj": "f8ef1b3546c6fe36ff046434aaf386c3fd8e179084ffe6956ad3a3c37c2595c0",
    "windows/Aura.App/Aura.App.csproj": "d3c02f366c1ee36377db079f0e4d4477284e4bd40e0846527abf24832860dbae",
}

DOCKERFILE = """FROM $base
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 TESTINGPLATFORM_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 NUGET_XMLDOC_MODE=skip
USER app
WORKDIR /deps/windows
COPY --chown=app windows/ /deps/windows/
RUN dotnet restore Aura.Core.Tests --locked-mode
"""
RUN = """  | "$docker" run --rm -i --init --network none --name "$name" -e AURA_WINDOWS_CORE_SECONDS="${AURA_WINDOWS_CORE_SECONDS:-900}" "$image" sh -c '
      mkdir -p /tmp/Aura && tar -xf - -C /tmp/Aura && cd /tmp/Aura/windows \\
      && dotnet restore Aura.Core.Tests --locked-mode -p:NuGetAudit=false >/tmp/restore.log 2>&1 || { cat /tmp/restore.log; exit 1; } \\
      && dotnet build Aura.Core.Tests --no-restore -c Release -clp:NoSummary -v quiet \\
      && timeout -k 30 "$AURA_WINDOWS_CORE_SECONDS" dotnet run --project Aura.Core.Tests --no-build -c Release -- "$@"\' sh "$@" &
"""


def files() -> dict[str, Path]:
    """Every file under windows/, but the Finder's own."""
    return {path.relative_to(WINDOWS).as_posix(): path for path in WINDOWS.rglob("*") if path.is_file() and path.name != ".DS_Store"}


def test_the_check_and_the_build_files_are_the_ones_recorded():
    import hashlib
    now = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in HELD}
    # A changed hash is a file to read through, as its own review: its diff first, its line here after
    # (Aura's review, 2026-12-25). The message gives each line as it would then read.
    changed = "\n".join(f'    "{name}": "{digest}",' for name, digest in now.items() if digest != HELD[name])
    assert not changed, f"changed since it was recorded; read each file's diff before its line in HELD is updated:\n{changed}"
    # Nothing built is ever here: the C# is built in a container, on GitHub or on the PC's own checkout. A
    # build folder holds files the build reads back in, so one in this checkout fails until it is removed.
    assert not [name for name in files() if {"bin", "obj"} & set(Path(name).parts)]
    assert (WINDOWS / ".gitignore").read_text() == "bin/\nobj/\n"
    # And nothing above windows/ that every project below would pick up by its name alone.
    above = {"Directory.Build.props", "Directory.Build.targets", "Directory.Build.rsp", "Directory.Packages.props", "nuget.config", "global.json"}
    assert not [path.name for path in ROOT.iterdir() if path.name.lower() in {name.lower() for name in above}]


def locked(path: Path) -> dict[str, tuple[str, str]]:
    (packages,) = json.loads(path.read_text())["dependencies"].values()  # one target framework
    return {name: (entry["resolved"], entry["contentHash"]) for name, entry in packages.items() if entry["type"] != "Project"}


def test_every_package_is_one_that_was_read_through_down_to_the_hash_of_its_file():
    assert locked(WINDOWS / "Aura.Core.Tests" / "packages.lock.json") == SCANNED
    assert locked(WINDOWS / "Aura.Core" / "packages.lock.json") == {}  # the library itself takes no package
    assert locked(WINDOWS / "Aura.Client" / "packages.lock.json") == {}  # and neither does the client: System.Net.Http is part of .NET
    assert locked(WINDOWS / "Aura.App" / "packages.lock.json") == {}  # nor the app: its windows are WPF, which is part of .NET on Windows
    assert sorted(name for name in files() if name.endswith("packages.lock.json")) == [
        "Aura.App/packages.lock.json", "Aura.Client/packages.lock.json", "Aura.Core.Tests/packages.lock.json", "Aura.Core/packages.lock.json"]


def test_nothing_under_windows_can_bring_a_package_in_another_way():
    there = files()
    assert {name for name in there if not name.endswith(".cs")} == NOT_SOURCE
    for name in NOT_SOURCE - {".gitignore"} - {name for name in NOT_SOURCE if name.endswith("packages.lock.json")}:
        text = there[name].read_text().lower()  # MSBuild takes its names in any case
        assert not [word for word in NEVER if word in text], name
    for project in ("Aura.Core/Aura.Core.csproj", "Aura.Client/Aura.Client.csproj", "Aura.Core.Tests/Aura.Core.Tests.csproj", "Aura.App/Aura.App.csproj"):
        assert re.findall(r"<Project(?:\s[^>]*)?>", there[project].read_text()) == ['<Project Sdk="Microsoft.NET.Sdk">'], project
    assert "PackageReference" not in there["Aura.Core/Aura.Core.csproj"].read_text()
    assert "PackageReference" not in there["Aura.Client/Aura.Client.csproj"].read_text()
    assert "PackageReference" not in there["Aura.App/Aura.App.csproj"].read_text()
    # A project refers to another only inside windows/: the client to the core, the tests and the app to both.
    referred = {project: re.findall(r'<ProjectReference Include="([^"]*)"', there[project].read_text()) for project in there if project.endswith(".csproj")}
    assert referred == {"Aura.Core/Aura.Core.csproj": [], "Aura.Client/Aura.Client.csproj": ["../Aura.Core/Aura.Core.csproj"],
                        "Aura.Core.Tests/Aura.Core.Tests.csproj": ["../Aura.Core/Aura.Core.csproj", "../Aura.Client/Aura.Client.csproj"],
                        "Aura.App/Aura.App.csproj": ["../Aura.Core/Aura.Core.csproj", "../Aura.Client/Aura.Client.csproj"]}
    asked = re.findall(r"<PackageReference ([^>]*)/>", there["Aura.Core.Tests/Aura.Core.Tests.csproj"].read_text())
    assert asked == ['Include="MSTest.TestFramework" Version="4.5.3" ', 'Include="MSTest.TestAdapter" Version="4.5.3" ']
    assert "<RestorePackagesWithLockFile>true</RestorePackagesWithLockFile>" in there["Directory.Build.props"].read_text()
    assert "<TreatWarningsAsErrors>true</TreatWarningsAsErrors>" in there["Directory.Build.props"].read_text()  # an audit warning fails a restore
    # One SDK, exactly, wherever this is built; and one source of packages, with none a machine's settings might add.
    assert json.loads(there["global.json"].read_text()) == {"sdk": {"version": SDK, "rollForward": "disable"}}
    sources = re.sub(r"<!--.*?-->", "", there["nuget.config"].read_text(), flags=re.DOTALL)
    assert re.findall(r"<(?!\?|/)[^>]+>", sources) == ["<configuration>", "<packageSources>", "<clear />",
                                                       '<add key="nuget.org" value="https://api.nuget.org/v3/index.json" protocolVersion="3" />']  # fmt: skip


def test_the_check_is_held_to_its_recorded_form():
    # The image: one line names it, by digest, and the Dockerfile is built from that line and nothing else.
    assert re.findall(r"^\s*base=.*$", SCRIPT, re.MULTILINE) == [f'base="mcr.microsoft.com/dotnet/sdk:{SDK}@{DIGEST}"']
    assert SCRIPT.count("<<DOCKERFILE\n" + DOCKERFILE + "DOCKERFILE\n") == 1 and SCRIPT.count("DOCKERFILE") == 2
    # Docker is asked five things, once each: whether it is up, whether the image exists, to build it, to run it, and to stop the run.
    assert sorted(re.findall(r'"\$docker" (\w+)', SCRIPT)) == ["build", "image", "info", "kill", "run"]
    code = "\n".join(line for line in SCRIPT.splitlines() if not line.lstrip().startswith("#"))
    assert not re.findall(r"\bdocker\s+(?:run|build|cp|exec|pull|create|start|compose)\b", code)  # and never by another name
    assert '"$docker" build -q -t "$image" "$context" >/dev/null\n' in SCRIPT
    # The one run: no network, nothing of this machine mounted, not root (the image's user), and exactly these commands.
    assert SCRIPT.count(RUN) == 1
    # What is copied in: the files git knows under the two folders, never an ignored one.
    assert SCRIPT.count("git ls-files") == 1 and "done < <(git ls-files -co --exclude-standard -z -- windows contract)\n" in SCRIPT
    assert 'if [[ ! -f "${project:h}/packages.lock.json" ]]; then' in SCRIPT  # a project with no lock file stops the check


def test_github_runs_the_same_tests_on_windows_and_on_linux():
    # Two jobs: the tests on Windows and on Linux, and the client's link against the real server on Linux,
    # which runs in containers and so sets up nothing but the shell its script is written in.
    assert re.findall(r"^\s*(?:- )?uses: (.+)$", WORKFLOW, re.MULTILINE) == ["actions/checkout@v4", "actions/setup-dotnet@v4", "actions/checkout@v4"]
    assert re.findall(r"^\s*run: (.+)$", WORKFLOW, re.MULTILINE) == [
        'for project in */*.csproj; do test -f "$(dirname "$project")/packages.lock.json" || { echo "$project has no packages.lock.json"; exit 1; }; done',
        "dotnet restore Aura.Core.Tests --locked-mode",
        "dotnet run --project Aura.Core.Tests --no-restore -c Release",
        "sudo apt-get update -qq && sudo apt-get install -y -qq zsh",
        "../scripts/verify-windows-real-server.sh",
    ]
    for held in ("os: [windows-latest, ubuntu-latest]", "branches: [main, windows]", "global-json-file: windows/global.json",
                 "defaults:\n  run:\n    shell: bash\n    working-directory: windows\n", "permissions:\n  contents: read\n",
                 'env:\n  DOTNET_CLI_TELEMETRY_OPTOUT: "1"\n  TESTINGPLATFORM_TELEMETRY_OPTOUT: "1"\n  DOTNET_NOLOGO: "1"\n'):  # fmt: skip
        assert WORKFLOW.count(held) == 1, held
    assert WORKFLOW.count("permissions:") == 1 and WORKFLOW.count("run:") == 6 and "continue-on-error" not in WORKFLOW
    assert re.findall(r"^  ([\w-]+):\n    name: ", WORKFLOW, re.MULTILINE) == ["windows-core", "real-server"]


def test_the_scripted_server_never_opens_this_machines_own_store_of_keys(monkeypatch):
    """On the Mac the server takes its store from the Keychain library whatever AURA_SECRETS_BACKEND says.
    So the scripted server gives the library itself a stand-in before it builds anything."""
    import httpx
    import keyring
    import scripted_server

    import aura.secrets

    real = object()  # what the library would hand out with nothing in its way
    monkeypatch.setattr(keyring, "get_keyring", lambda: real)
    monkeypatch.setattr(aura.secrets, "_scratch_store", lambda: real)
    monkeypatch.setenv("AURA_SECRETS_BACKEND", "keychain")
    for name in ("get", "post", "request", "stream"):
        monkeypatch.setattr(httpx, name, getattr(httpx, name))  # put back after the test
    assert aura.secrets.default_backend(mac=True) is real
    scripted_server.isolate()
    for mac in (True, False):
        assert type(aura.secrets.default_backend(mac=mac)).__name__ == "MemoryKeyring", mac
    assert type(aura.secrets.Secrets(audit_record=lambda *a, **k: None).backend).__name__ == "MemoryKeyring"
    with pytest.raises(httpx.ConnectError):
        httpx.get("http://127.0.0.1:9/")


def test_the_link_is_run_against_a_scripted_server_that_holds_no_key_and_reaches_nothing():
    driver = (ROOT / "scripts" / "verify-windows-real-server.sh").read_text()
    code = "\n".join(line for line in driver.splitlines() if not line.lstrip().startswith("#"))
    # Two containers and nothing else: the server in the Linux suite's image with no network at all, and the
    # one test in the library's image, inside the server's network. Each image is named by its own script.
    runs = re.findall(r'"\$docker" run ([^\n]*)', code)
    assert [re.findall(r"--network (\S+)", run) for run in runs] == [["none"], ['"container:$name"']]
    assert all(run.startswith("--rm -i --init --network ") for run in runs)
    assert sorted(re.findall(r'"\$docker" (\w+)', code)) == ["info", "kill", "run", "run"]
    assert not re.findall(r"\bdocker\s+(?:run|build|cp|exec|pull|create|start|compose)\b", code)  # and never by another name
    # Nothing of this machine is mounted, no port is published, and neither container is given more than a container has.
    for run in runs:  # what Docker is told, up to the image's name
        assert not re.findall(r"(?:^|\s)(?:-v|--volume|--mount|-p|--publish|--privileged|--cap-add|--pid|--ipc|--device|--user|-u)(?:\s|=)", run), run
    assert 'linux="$(AURA_LINUX_IMAGE_ONLY=1 "$repo/scripts/verify-linux.sh")"' in code
    assert 'windows="$(AURA_WINDOWS_CORE_IMAGE_ONLY=1 "$repo/scripts/verify-windows-core.sh")"' in code
    assert runs[0].endswith(' "$linux" sh -c \'') and runs[1].endswith(' "$windows" sh -c \'')
    # The token: made here, handed to each container by name through the environment, in no command line, never printed.
    assert code.count("AURA_SCRIPTED_TOKEN=") == 1 and 'export AURA_SCRIPTED_TOKEN="$(od -An -N32 -tx1 /dev/urandom' in code
    assert "-e AURA_SCRIPTED_TOKEN -e" in runs[0] and "-e AURA_REAL_SERVER_TOKEN " in runs[1] and "TOKEN=" not in runs[0] + runs[1]
    assert not re.findall(r"(?:echo|print|printf)[^\n]*TOKEN", code)
    # The test's own result decides, and it fails where it can't find the server it was started for.
    assert "export AURA_REAL_SERVER_REQUIRED=1 " in code and "-e AURA_REAL_SERVER_REQUIRED " in runs[1]
    assert '-- --filter "FullyQualifiedName~RealServerTests"\'\n' in driver and "tests/scripted_server.py /tmp/data" in code
    assert not re.findall(r"\b(?:curl|wget|ssh|nc|pip|pipx|sudo|uv)\b", code)
    # Each of the two scripts answers with its image's name when it is asked for that alone, after it has built it.
    for script, word in (("verify-linux.sh", "AURA_LINUX_IMAGE_ONLY"), ("verify-windows-core.sh", "AURA_WINDOWS_CORE_IMAGE_ONLY")):
        text = (ROOT / "scripts" / script).read_text()
        asked = f'if [[ -n "${{{word}:-}}" ]]; then print -r -- "$image"; exit 0; fi\n'
        assert text.count(asked) == 1 and text.index('"$docker" build -q -t "$image"') < text.index(asked) < text.index('"$docker" run '), script
    server = (ROOT / "tests" / "scripted_server.py").read_text()
    assert 'sock.bind(("127.0.0.1", 0))' in server and server.count("    isolate()\n    told = Told()\n") == 1
    assert server.index("    isolate()\n") < server.index("make_aura(offline_settings(folder)")  # before any store is made
    assert server.index('if sys.platform == "darwin":') < server.index("    isolate()\n")  # and never on a Mac at all
    assert "offline_settings(folder)" in server and "create_app(served, token, told)" in server
