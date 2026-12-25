"""Package provenance follows the machine (the Windows design, phase W0, T7). Synthetic data only.

The Workshop resolved and chose packages for Linux on ARM alone, the kind of container an Apple
Silicon Mac runs. A PC runs x86-64 ones. The resolver, the file chosen for the sandbox and the file
chosen for Create's container all go by one name for the machine, and nothing is carried from one
architecture to another: a file is chosen for this machine or not at all."""

import pytest

from aura.governor import module_audit, needs, provenance

ARM = "manylinux_2_17_aarch64.manylinux2014_aarch64"
X86 = "manylinux_2_17_x86_64.manylinux2014_x86_64"


def files(*names):
    return [{"packagetype": "bdist_wheel", "filename": name} for name in names]


@pytest.mark.parametrize("reported, name", [("arm64", "aarch64"), ("aarch64", "aarch64"), ("AMD64", "x86_64"),
                                            ("x86_64", "x86_64"), ("riscv64", "riscv64")])
def test_the_machine_is_named_as_linux_and_package_files_name_it(reported, name):
    assert provenance.linux_machine(reported) == name


def test_this_machine_is_named_as_it_is():
    # The suite pins provenance.MACHINE to an ARM machine (conftest.py), so this asks the function
    # itself: on the machine the tests run on, the name is the one its package files carry.
    import platform

    named = provenance.linux_machine()
    assert named == {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64", "amd64": "x86_64"}[platform.machine().lower()]


def test_a_machine_that_cant_be_told_takes_no_built_file(monkeypatch):
    monkeypatch.setattr(provenance.platform, "machine", lambda: "")
    monkeypatch.setattr(provenance, "MACHINE", provenance.linux_machine())
    assert provenance.MACHINE == "unknown"
    assert module_audit.for_sandbox(files(f"a-1-cp312-cp312-{ARM}.whl", f"a-1-cp312-cp312-{X86}.whl")) is None
    assert module_audit.for_sandbox(files(f"a-1-cp312-cp312-{ARM}.whl", "a-1-py3-none-any.whl"))["filename"] == "a-1-py3-none-any.whl"


def test_a_name_that_begins_another_machines_is_not_that_machine(monkeypatch):
    monkeypatch.setattr(provenance, "MACHINE", "ppc64")
    assert module_audit.for_sandbox(files("a-1-cp312-cp312-manylinux_2_17_ppc64le.manylinux2014_ppc64le.whl")) is None
    assert module_audit.for_sandbox(files("a-1-cp312-cp312-manylinux_2_17_ppc64.manylinux2014_ppc64.whl")) is not None
    monkeypatch.setattr(provenance, "MACHINE", "x86_64")
    assert module_audit.for_sandbox(files("a-1-cp312-cp312-musllinux_1_2_x86_64.whl", "a-1-cp312-cp312-win_amd64.whl")) is None


def test_older_x86_file_names_are_this_machines_and_arm_has_none(monkeypatch):
    # x86-64 files are still published as manylinux1 and manylinux2010, which the resolver accepts.
    version = "cp" + needs.PYTHON.replace(".", "")
    old = ("a-1-py2.py3-none-manylinux1_x86_64.manylinux_2_5_x86_64.whl", f"a-1-{version}-{version}-manylinux_2_12_x86_64.manylinux2010_x86_64.whl")
    monkeypatch.setattr(provenance, "MACHINE", "x86_64")
    for name in old:
        assert needs.wheel_for(files(name))["filename"] == name
    assert needs.wheel_for(files(f"a-1-{version}-{version}-manylinux_2_39_x86_64.whl")) is None  # newer than the container
    monkeypatch.setattr(provenance, "MACHINE", "aarch64")
    for name in old:
        assert needs.wheel_for(files(name)) is None
    assert needs.wheel_for(files(f"a-1-{version}-{version}-manylinux_2_12_aarch64.whl")) is None  # unchanged for ARM


@pytest.mark.parametrize("docker, machine, same", [("linux/arm64", "aarch64", True), ("linux/amd64", "x86_64", True),
                                                   ("linux/amd64", "aarch64", False), ("linux/arm64", "x86_64", False),
                                                   ("", "aarch64", False)])
def test_an_images_platform_is_compared_with_this_machine(monkeypatch, docker, machine, same):
    monkeypatch.setattr(provenance, "MACHINE", machine)
    assert provenance.same_machine(docker) is same


@pytest.mark.parametrize("machine, mine, other", [("aarch64", ARM, X86), ("x86_64", X86, ARM)])
def test_each_chooser_takes_this_machines_file_and_never_the_others(monkeypatch, machine, mine, other):
    monkeypatch.setattr(provenance, "MACHINE", machine)
    both = files(f"a-1-cp312-cp312-{other}.whl", f"a-1-cp312-cp312-{mine}.whl", "a-1-cp312-cp312-macosx_11_0_arm64.whl")
    assert module_audit.for_sandbox(both)["filename"] == f"a-1-cp312-cp312-{mine}.whl"
    assert module_audit.for_sandbox(files(f"a-1-cp312-cp312-{other}.whl")) is None
    version = "cp" + needs.PYTHON.replace(".", "")
    both = files(f"a-1-{version}-{version}-{other}.whl", f"a-1-{version}-{version}-{mine}.whl")
    assert needs.wheel_for(both)["filename"] == f"a-1-{version}-{version}-{mine}.whl"
    assert needs.wheel_for(files(f"a-1-{version}-{version}-{other}.whl")) is None
    # A file with no compiled code suits every machine and still comes first.
    assert needs.wheel_for([*both, *files("a-1-py3-none-any.whl")])["filename"] == "a-1-py3-none-any.whl"


@pytest.mark.parametrize("machine", ["aarch64", "x86_64"])
def test_a_requirement_for_another_machine_is_not_this_ones(monkeypatch, machine):
    from packaging.requirements import Requirement

    monkeypatch.setattr(provenance, "MACHINE", machine)
    found = needs.Result("a", "1", metadata=("Metadata-Version: 2.1\nName: a\nVersion: 1\n"
                                             f'Requires-Dist: b; platform_machine == "{machine}"\n'
                                             'Requires-Dist: c; platform_machine == "s390x"\n'))
    assert [r.name for r in needs._requires(found)] == [Requirement("b").name]


@pytest.mark.parametrize("machine", ["aarch64", "x86_64"])
def test_the_resolver_asks_for_this_machine(monkeypatch, machine):
    asked = []

    def run(command, **kwargs):
        asked.append(command)
        raise provenance.subprocess.SubprocessError("stopped here")

    monkeypatch.setattr(provenance, "MACHINE", machine)
    monkeypatch.setattr(provenance.subprocess, "run", run)
    with pytest.raises((ValueError, provenance.subprocess.SubprocessError)):
        provenance.resolve(["a==1"], uv="/nonexistent/uv")
    assert asked[0][asked[0].index("--python-platform") + 1] == f"{machine}-manylinux_2_28"
