"""The module allowlist (Aura/docs/specs/module-allowlist-design.md, the user, 2026-12-17)."""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from test_governor import OLD, env, offline_provenance, release, workshop_client  # noqa: F401  (two fixtures; the second applies to every test)

from aura.governor import SEVERITY, AuditReport, Finding, module_audit, modules
from aura.governor import provenance as prov
from aura.governor import workshop as ws
from aura.governor.module_audit import audit_package
from aura.governor.reasons import explain
from aura.skills import dependency_image_for, dockerfile, load_manifest

REPO = Path(__file__).resolve().parents[1]


def imports(tmp_path, code, name="skill.py", allowed=None, **others):
    folder = tmp_path / "demo"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(code + "\n")
    for other, text in others.items():
        (folder / f"{other}.py").write_text(text)
    return modules.check_imports(folder, allowed or modules.Allowed(), ["pypdf==7.1.1"])


# ── M1: an import that isn't on the list ────────────────────────────────────────────────────


@pytest.mark.parametrize("code, named", [
    ("import sqlite3", "sqlite3"), ("import gzip as re", "gzip"), ("from curses import ascii", "curses"), ("import json, shutil", "shutil"),
    ("def run(args):\n    import sys", "sys"), ("from xml.etree import ElementTree", "xml"), ("import yaml", "yaml"), ("import _json", "_json"),
    ("from pathlib import os", "os"), ("import pathlib\npathlib.os.listdir('/vault')", "os"), ("import json\njson.codecs.open('x')", "codecs"),
    ("import os", "os"), ("import tempfile", "tempfile")])
def test_imports_off_the_list_are_red_with_their_place(tmp_path, code, named):
    found = imports(tmp_path, code)
    assert [(f.check, f.severity) for f in found] == [("modules", "red")] and f"({named})" in found[0].message, found
    assert found[0].detail.startswith("demo/skill.py:") and all(explain(found[0].check, found[0].message))


@pytest.mark.parametrize("code", [
    "from __future__ import annotations\nimport json, re, math", "import collections.abc\nfrom collections import abc", "from datetime import datetime as d\nd.now()",
    "import helper\nfrom helper import thing", "from . import helper", "from pypdf import PdfReader", "import random\nrandom.random()", "x = 'import sqlite3'"])
def test_imports_on_the_list_pass(tmp_path, code):
    found = imports(tmp_path, code, helper="thing = 1\n")
    assert [f.severity for f in found] == ["pass"], found


def test_imports_of_a_test_may_use_os_and_tempfile_and_nothing_else_may(tmp_path):
    assert [f.severity for f in imports(tmp_path, "import os, tempfile\nos.stat('/tmp')", name="test_skill.py")] == ["pass"]
    assert "sqlite3" in imports(tmp_path, "import sqlite3", name="test_skill.py")[0].message


def test_imports_of_a_file_named_like_a_standard_module_are_judged_as_that_module(tmp_path):
    # Python takes its own `os` before a skill's os.py, so the name can't hide behind the skill's own file.
    assert "(shutil)" in imports(tmp_path, "import shutil", shutil="x = 1\n")[0].message


def test_imports_the_scan_already_refuses_are_named_once(tmp_path):
    assert [f.severity for f in imports(tmp_path, "import socket, subprocess")] == ["pass"]  # red from the static scan


def test_imports_of_every_skill_in_the_repository_pass():
    for folder in sorted(p.parent for p in (REPO / "skills").glob("*/skill.toml")):
        found = modules.check_imports(folder, modules.Allowed(), load_manifest(folder)["dependencies"])
        assert [f.severity for f in found] == ["pass"], (folder.name, found)


def test_imports_off_the_list_block_the_audit(env):  # noqa: F811
    settings, workshop, _, sandbox = env
    source = settings.skills_inbox / "pdf_text" / "skill.py"
    source.write_text("import sqlite3\n" + source.read_text())
    task = workshop.propose("pdf_text", wait=True)
    assert task.report.blocked and any("(sqlite3)" in f.message for f in task.report.findings) and not sandbox.built


LOGGING = modules.Allowed(standard=frozenset({"logging", "sys"}))
NUMPY = modules.Allowed(packages={("numpy", "2.5.5"): ("numpy",)}, hashes={("numpy", "2.5.5"): "ab" * 32})


@pytest.mark.parametrize("code, named", [  # code review and security review, 2026-12-17
    ("from dataclasses import inspect\ninspect.importlib.import_module('x')", "inspect"),
    ("import dataclasses as d\nd.inspect.getsource(1)", "inspect"),
    ("import logging.handlers\nlogging.handlers.socket.socket()", "socket"),
    ("from logging import handlers\nhandlers.socket.socket()", "socket"),
    ("from json import tool as t\nt.argparse", "argparse"),
    ("import json\ngetattr(json, 'codecs').open('x')", "codecs"),
    ("import json\ngetattr(json.decoder, 'scanner')\njson.encoder.re.copyreg", "copyreg"),
    ("import helper\nhelper.json.codecs.open('x')", "codecs"), ("from helper import json as j\nj.codecs", "codecs")])
def test_imports_taken_through_another_module_are_red(tmp_path, code, named):
    found = imports(tmp_path, code, allowed=LOGGING, helper="import json\n")
    assert [f.severity for f in found] == ["red"] and f"({named})" in found[0].message, found


@pytest.mark.parametrize("code", [
    "import json\ndef f(m):\n    return m.codecs\nf(json)", "import json\nj = json", "import json\nfor m in (json,):\n    m.codecs",
    "from operator import attrgetter\nimport json\nattrgetter('codecs')(json)", "import json\nmatch json:\n    case object(codecs=c):\n        c",
    "import json\ndef f(m=json):\n    return m", "class A:\n    import json\nA.json.codecs", "import json\nx = [json.decoder]", "import helper\nprint(helper)",
    "from uuid import *", "from helper import *"])
def test_imports_handed_on_are_red_because_nobody_can_follow_them(tmp_path, code):
    found = imports(tmp_path, code, helper="import json\n")
    assert found and {f.severity for f in found} == {"red"} and all(all(explain(f.check, f.message)) for f in found), found


@pytest.mark.parametrize("code", [
    "import numpy as np\nnp.array([1])\nnp.trace(x)", "import sys\nsys.platform", "import helper\nhelper.select([1])", "from datetime import datetime, time\nprint(datetime, time)",
    "import json\nx = json.loads\nprint(json.JSONDecodeError, json.decoder.JSONDecoder)", "from copy import copy\ncopy(copy)", "from random import random\nprint(random)",
    "try:\n    import json\nexcept ImportError:\n    json = None\nif json is None:\n    raise SystemExit", "import json\nhasattr(json, 'x')"])
def test_imports_whose_own_parts_share_a_modules_name_pass(tmp_path, code):
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "helper.py").write_text("def select(rows):\n    return rows\n")
    (folder / "skill.py").write_text(code + "\n")
    allowed = modules.Allowed(LOGGING.standard, NUMPY.packages, NUMPY.hashes)
    assert [f.severity for f in modules.check_imports(folder, allowed, ["numpy==2.5.5"])] == ["pass"]


@pytest.mark.parametrize("code", [  # the re-check, 2026-12-17: each of these passed
    "import json\njson in helper.thing", "import json\njson == helper.thing", "import json\ndef hasattr(m, n):\n    return m.codecs\nhasattr(json, 'x')",
    "import json\ndef f(getattr):\n    return getattr(json, 'loads')", "from pypdf.constants import enum as e\ne.bltns", "import pypdf\nhelper.f(pypdf.constants.enum)",
    "from pypdf.generic import secrets", "from pypdf._writer import PdfWriter", "import pypdf\npypdf._writer", "from test_skill import ls", "from . import test_skill",
    "from pathlib import PurePath\nPurePath._flavour.os", "def f(self):\n    return self._flavour\nclass A:\n    _flavour = 1", "from operator import attrgetter\nattrgetter('_flavour.os')",
    "import enum\nenum.Enum._convert_('X', 'enum', bool)", "def f():\n    pass\nf.__closure__", "from typing import get_type_hints", "import typing\ntyping.ForwardRef('x')",
    "import functools\n@functools.singledispatch\ndef f(x):\n    pass", "match helper.thing:\n    case object(_flavour=x):\n        x"])
def test_imports_reached_by_a_detour_are_red(tmp_path, code):
    found = imports(tmp_path, f"import helper\n{code}", helper="thing = 1\ndef f(x):\n    return x\n")
    assert found and {f.severity for f in found} == {"red"} and all(all(explain(f.check, f.message)) for f in found), found


@pytest.mark.parametrize("code", [
    "class A:\n    def __init__(self):\n        self._x = 1\n    def same(self, other):\n        return other._x == self._x\nprint(type(A()).__name__)",
    "import helper\nhelper._private()", "from collections import namedtuple\nP = namedtuple('P', 'a')\nP(1)._replace(a=2)._asdict()",
    "class B(dict):\n    def __init__(self):\n        super().__init__()", "import numpy as np\nnp.random.rand(3)\nnp.select([], [])"])
def test_imports_rules_leave_a_skills_own_private_names_alone(tmp_path, code):
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "helper.py").write_text("def _private():\n    return 1\n")
    (folder / "skill.py").write_text(code + "\n")
    found = modules.check_imports(folder, NUMPY, ["numpy==2.5.5"])
    assert [f.severity for f in found] == ["pass"], found


def test_imports_of_the_skills_own_file_come_before_the_package_of_that_name(tmp_path):
    found = imports(tmp_path, "from pypdf import json as j\nj.codecs", pypdf="import json\n")
    assert "(codecs)" in found[0].message, found


@pytest.mark.parametrize("decoy", ["numpy/x.py", "numpy.PY", "numpy/__INIT__.py"])
def test_imports_arent_the_skills_own_by_a_decoy(tmp_path, decoy):
    folder = tmp_path / "demo"
    (folder / decoy).parent.mkdir(parents=True)
    (folder / decoy).write_text("x = 1\n")
    (folder / "skill.py").write_text("import numpy\nnumpy.zeros(1)\n")
    assert "(numpy)" in modules.check_imports(folder, modules.Allowed(), [])[0].message


def test_imports_of_an_approved_package_need_that_version_in_the_manifest(tmp_path):
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "skill.py").write_text("import numpy\n")
    for declared, severity in (([], "red"), (["numpy==2.5.4"], "red"), (["numpy==2.5.5"], "pass")):
        found = modules.check_imports(folder, NUMPY, declared)
        assert [f.severity for f in found] == [severity] and (severity == "pass" or "skill.toml" in found[0].message), found


# ── M2: the licence ─────────────────────────────────────────────────────────────────────────


def index(info, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        if "osv.dev" in request.url.host:
            return httpx.Response(200, json={"vulns": []})
        return httpx.Response(200, json={"info": {"version": "1.0.0", **info}, "releases": {**OLD, "1.0.0": release()}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def classed(*names):
    return {"classifiers": [f"License :: {n}" for n in names]}


@pytest.mark.parametrize("info", [
    {"license_expression": "MIT"}, {"license_expression": "BSD-3-Clause"}, {"license_expression": "Apache-2.0 OR GPL-3.0-only"}, {"license_expression": "(MIT AND psf-2.0)"},
    classed("OSI Approved :: BSD License"), classed("OSI Approved", "OSI Approved :: Apache Software License"), {"license": "MIT License"}, {"license": "ISC"}])
def test_licence_permissive_passes(info):
    assert [f.severity for f in prov.check_package("goodlib", "1.0.0", client=index(info)).findings] == ["pass"], info


@pytest.mark.parametrize("info, says", [
    ({"license_expression": "GPL-3.0-only"}, "GPL-3.0-only"), ({"license_expression": "MIT AND LGPL-2.1-only"}, "LGPL"), ({"license_expression": "Apache-2.0 WITH LLVM-exception"}, "WITH"),
    ({"license_expression": "MIT OR"}, "MIT OR"), (classed("OSI Approved :: MIT License", "OSI Approved :: GNU General Public License v3 (GPLv3)"), "GNU"),
    ({"license_expression": "GPL-3.0-only", "license": "MIT"}, "GPL"), ({}, "no licence"), ({"license": "see the file LICENSE, which is MIT-like"}, "see the file"), (classed("OSI Approved"), "no licence")])
def test_licence_that_isnt_permissive_or_readable_is_red(info, says):
    found = [f for f in prov.check_package("otherlib", "1.0.0", client=index(info)).findings if f.severity == "red"]
    assert len(found) == 1 and says in f"{found[0].message} {found[0].detail}" and "licence" in explain("provenance", found[0].message)[0], found


def test_licence_is_read_for_the_version_asked_about():
    seen = []
    prov.check_package("goodlib", "0.3.0", client=index({"license_expression": "MIT"}, seen))
    assert "https://pypi.org/pypi/goodlib/0.3.0/json" in seen


# ── M3: the whole dependency tree ───────────────────────────────────────────────────────────


def test_tree_with_an_unlisted_package_is_blocked_before_anything_is_built(env, monkeypatch):  # noqa: F811
    _, workshop, _, sandbox = env
    monkeypatch.setattr(ws, "resolve", lambda reqs: [("pypdf", "7.1.1"), ("hidden-helper", "2.0.0")])
    task = workshop.propose("pdf_text", wait=True)
    flags = [f for f in task.report.findings if f.check == "modules" and f.severity == "red"]
    assert len(flags) == 1 and "hidden-helper 2.0.0" in flags[0].message and all(explain("modules", flags[0].message))
    assert task.report.blocked and not sandbox.built


def test_tree_needs_the_exact_version():
    allowed = modules.Allowed()
    assert allowed.package("pypdf", "7.1.1") and allowed.package("PyPDF", "7.1.1") and not allowed.package("pypdf", "7.1.2")


def test_tree_counts_what_the_user_added(env, monkeypatch):  # noqa: F811
    settings, workshop, _, _ = env
    monkeypatch.setattr(ws, "resolve", lambda reqs: [("pypdf", "7.1.1"), ("hidden-helper", "2.0.0")])
    modules.ModuleList(settings.data_dir / modules.FILE).add_package("hidden_helper", "2.0.0", ["hidden_helper"], "MIT", "ab" * 32)
    task = workshop.propose("pdf_text", wait=True)
    assert not task.report.blocked, [f for f in task.report.findings if f.severity == "red"]


@pytest.mark.parametrize("text", ["{", "[]", '{"standard": [], "packages": {}}', '{"standard": {}, "packages": {"a": ["1"]}}', '{"standard": {"sqlite3": 1}, "packages": {}}'])
def test_tree_a_damaged_list_counts_for_nothing_and_is_never_replaced(tmp_path, text):
    path = tmp_path / modules.FILE
    path.write_text(text)
    kept = modules.ModuleList(path)
    with pytest.raises(modules.ModuleListError):
        kept.allowed()
    with pytest.raises(modules.ModuleListError):
        kept.add_standard("sqlite3")
    assert path.read_text() == text


def test_tree_an_audit_says_that_the_list_is_damaged(env):  # noqa: F811
    settings, workshop, *_ = env
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / modules.FILE).write_text("{")
    task = workshop.propose("pdf_text", wait=True)
    assert task.report.blocked and any(f.check == "modules" and "can't be read" in f.message for f in task.report.findings)


def test_tree_the_list_is_private_and_survives_a_second_addition(tmp_path):
    kept = modules.ModuleList(tmp_path / modules.FILE)
    kept.add_standard("sqlite3")
    kept.add_package("Attrs", "24.2.0", ["attr", "attrs"], "MIT", "cd" * 32)
    allowed = kept.allowed()
    assert allowed.standard_module("sqlite3") and "attr" in allowed.listed()["attrs", "24.2.0"] and allowed.package("attrs", "24.2.0")
    assert (tmp_path / modules.FILE).stat().st_mode & 0o777 == 0o600 and set(json.loads((tmp_path / modules.FILE).read_text())) == {"standard", "packages"}


# ── M4: one request, one audit, one decision ────────────────────────────────────────────────

INIT = b"import re\n\n\ndef clean(text):\n    return re.sub('x', '', text)\n"
UNIVERSAL = "goodlib-1.0.0-py3-none-any.whl"


def wheel(files=None, dist="goodlib-1.0.0.dist-info"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in (files or {"goodlib/__init__.py": INIT}).items():
            archive.writestr(name, data)
        archive.writestr(f"{dist}/METADATA", "Name: goodlib\n")
    return out.getvalue()


def shop(data, name=UNIVERSAL, sha=None, info=None, host="files.pythonhosted.org", served=None, extra=()):
    entry = {"packagetype": "bdist_wheel", "filename": name, "url": f"https://{host}/x/{name}", "size": len(data),
             "digests": {"sha256": sha or hashlib.sha256(data).hexdigest()}, **release()[0]}

    def handler(request: httpx.Request) -> httpx.Response:
        if "osv.dev" in request.url.host:
            return httpx.Response(200, json={"vulns": []})
        if request.url.host == "pypi.org":
            return httpx.Response(200, json={"info": {"version": "1.0.0", "license_expression": "MIT", **(info or {})},
                                             "releases": {**OLD, "1.0.0": [*extra, entry]}})
        if served is not None:
            served.append(str(request.url))
        return httpx.Response(200, content=data)
    return httpx.Client(transport=httpx.MockTransport(handler))


def worst(result):
    return max((f.severity for f in result.findings), key=SEVERITY.index)


def test_request_for_a_clean_package_reads_its_file_and_binds_its_hash():
    data = wheel()
    result = audit_package("goodlib", "1.0.0", client=shop(data))
    assert worst(result) in ("pass", "info") and result.imports == ["goodlib"] and result.licence == "MIT", result
    assert result.sha256 == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("files, says", [
    ({"goodlib/__init__.py": INIT, "goodlib.pth": b"import os"}, "start-up hook"),
    ({"goodlib/__init__.py": INIT, "goodlib-1.0.0.data/platlib/x.PTH": b"x"}, "start-up hook"),
    ({"goodlib/__init__.py": INIT, "sitecustomize.py": b"x = 1"}, "start-up hook"),
    ({"goodlib/__init__.py": INIT, "sitecustomize/__init__.py": b"x = 1"}, "start-up hook"),
    ({"goodlib/__init__.py": INIT, "usercustomize.cpython-312-aarch64-linux-gnu.so": b"x"}, "start-up hook"),
    ({"goodlib/__init__.py": INIT, "goodlib-1.0.0.data/purelib/sitecustomize.py": b"x = 1"}, "start-up hook"),
    ({"goodlib/__init__.py": INIT, "goodlib-1.0.0.data/scripts/rm": b"#!/bin/sh"}, "outside the packages folder"),
    ({"goodlib/__init__.py": INIT, "goodlib-1.0.0.data/data/lib/python3.12/os.py": b"x = 1"}, "outside the packages folder"),
    ({"goodlib/__init__.py": INIT, "goodlib-1.0.0.dist-info/entry_points.txt": b"[console_scripts]\npython3 = goodlib:clean\n"}, "a command"),
    ({"goodlib/__init__.py": INIT, "goodlib-1.0.0.dist-info/entry_points.txt": b"[console_scripts]\n../lib/x.py = goodlib:clean\n"}, "a command"),
    ({"README.txt": b"nothing to import"}, "nothing that can be imported")])
def test_request_with_a_hook_or_nothing_inside_is_blocked(files, says):
    result = audit_package("goodlib", "1.0.0", client=shop(wheel(files)))
    flags = [f for f in result.findings if f.severity == "red"]
    assert len(flags) == 1 and says in flags[0].message and all(explain(flags[0].check, flags[0].message)), result.findings


@pytest.mark.parametrize("files, says, place", [
    ({"goodlib/__init__.py": b"import socket\n"}, "uses the network (socket)", "goodlib/__init__.py:1"),
    ({"goodlib/__init__.py": INIT, "goodlib/fast.cpython-312-aarch64-linux-gnu.so": b"\x7fELF\x02"}, "compiled code", "goodlib/fast"),
    ({"goodlib/__init__.py": INIT, "goodlib/data.bin": b"\x7fELF\x02"}, "compiled code", "goodlib/data.bin"),
    ({"goodlib/__init__.py": "x = 'a\u200bb'\n".encode()}, "hidden characters", "goodlib/__init__.py:1"),
    ({"goodlib/__init__.py": b"import subprocess\ngetattr(x, y)\nx.__dict__\n"}, "its own code runs other programs", "goodlib/__init__.py:1"),
    ({"goodlib/__init__.py": b"import importlib\n"}, "its own code imports code by name", "goodlib/__init__.py:1"),
    ({"goodlib/__init__.py": b"def broken(:\n"}, "not valid Python", "goodlib/__init__.py")])
def test_request_shows_what_the_user_has_to_judge(files, says, place):
    result = audit_package("goodlib", "1.0.0", client=shop(wheel(files)))
    flags = [f for f in result.findings if f.severity == "yellow"]
    assert len(flags) == 1 and says in flags[0].message and place in flags[0].detail and worst(result) == "yellow", result.findings
    assert all(explain(flags[0].check, flags[0].message))


def test_request_groups_one_kind_of_use_into_one_line():
    files = {f"goodlib/m{i}.py": b"import socket\n" for i in range(30)} | {"goodlib/__init__.py": INIT}
    flags = [f for f in audit_package("goodlib", "1.0.0", client=shop(wheel(files))).findings if f.severity == "yellow"]
    assert len(flags) == 1 and "30 places" in flags[0].message


def test_request_whose_file_isnt_the_indexs_is_blocked_unread():
    result = audit_package("goodlib", "1.0.0", client=shop(wheel(), sha="0" * 64))
    assert worst(result) == "red" and not result.imports and any("isn't the one the index names" in f.message for f in result.findings)


def test_request_never_fetches_from_another_address_or_after_a_red_finding():
    served = []
    assert worst(audit_package("goodlib", "1.0.0", client=shop(wheel(), host="evil.example", served=served))) == "red" and not served
    assert worst(audit_package("goodlib", "1.0.0", client=shop(wheel(), info={"license_expression": "GPL-3.0-only"}, served=served))) == "red" and not served


def test_request_refuses_a_file_that_unpacks_without_end(monkeypatch):
    monkeypatch.setattr(module_audit, "MAX_UNPACKED", 1000)
    result = audit_package("goodlib", "1.0.0", client=shop(wheel({"goodlib/__init__.py": b"#" * 5000})))
    assert worst(result) == "red" and any("too large" in f.message for f in result.findings)


def test_request_reads_the_file_that_the_sandbox_would_install():
    def chosen(*names):
        found = module_audit.for_sandbox([{"packagetype": "bdist_wheel", "filename": n} for n in names])
        return found and found["filename"]
    assert chosen("a-1-cp312-cp312-macosx_11_0_arm64.whl", "a-1-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl").endswith("2014_aarch64.whl")
    assert chosen("a-1-cp39-abi3-manylinux_2_28_aarch64.whl", "a-1-py3-none-any.whl") == "a-1-py3-none-any.whl"
    assert chosen("a-1-cp313-cp313-manylinux_2_28_aarch64.whl", "a-1-py2-none-any.whl") is None


def test_request_for_a_standard_module_says_what_it_is_and_what_it_does():
    result = module_audit.audit_standard("shutil")
    assert worst(result) in ("pass", "info", "yellow") and any("Python's own" in f.message for f in result.findings)
    for name in ("socket", "subprocess", "importlib", "ctypes", "asyncio", "os", "posix", "ssl", "concurrent"):
        blocked = module_audit.audit_standard(name)
        assert worst(blocked) == "red" and all(explain(f.check, f.message) for f in blocked.findings if f.severity == "red"), name


def test_request_approved_puts_exactly_that_module_on_the_list(env):  # noqa: F811
    settings, workshop, *_ = env
    task = workshop.request_module("sqlite3", wait=True)
    assert (task.kind, task.stage) == ("module", "awaiting") and not workshop.modules.allowed().standard_module("sqlite3")
    assert workshop.decide(task.id, True).stage == "deployed"
    assert workshop.modules.allowed().standard_module("sqlite3") and not workshop.modules.allowed().standard_module("gzip")
    events = [json.loads(line) for line in settings.audit_log.read_text().splitlines()]
    assert [e["event"] for e in events if e["event"].startswith("module_")] == ["module_requested", "module_audited", "module_approved"]
    with pytest.raises(ws.WorkshopError, match="already"):
        workshop.request_module("sqlite3", wait=True)


def test_request_for_a_package_then_installs_only_the_file_that_was_read(env, monkeypatch):  # noqa: F811
    _, workshop, _, sandbox = env
    result = module_audit.Result("hidden-helper", "2.0.0", [Finding("modules", "info", "read")], ["hidden_helper"], "MIT", "ab" * 32)
    monkeypatch.setattr(ws.module_audit, "audit_package", lambda name, version: result)
    workshop.decide(workshop.request_module("Hidden_Helper", "2.0.0", wait=True).id, True)
    monkeypatch.setattr(ws, "resolve", lambda reqs: [("pypdf", "7.1.1"), ("hidden-helper", "2.0.0")])
    built = []
    monkeypatch.setattr(sandbox, "build_image", lambda tag, text, on_status=None: built.append(text))
    assert not workshop.propose("pdf_text", wait=True).report.blocked
    fetch, install = built[0].splitlines()[1:]
    assert f"hidden-helper==2.0.0 --hash=sha256:{'ab' * 32}" in fetch and "pypdf==7.1.1 --hash=sha256:" in fetch
    assert "pip download" in fetch and "--require-hashes" in fetch and "pip install" not in fetch
    assert install.startswith("RUN --network=none pip install") and "--no-index" in install and "&&" not in install


def test_request_another_file_of_the_same_version_gets_another_image():
    pins = [("goodlib", "1.0.0")]
    one, other = ({pins[0]: digit * 64} for digit in "ab")
    assert dependency_image_for(pins, one) != dependency_image_for(pins, other)
    with pytest.raises(KeyError):
        dockerfile(pins, {})  # never installed without the hash of the file that was read


def test_request_denied_or_blocked_adds_nothing(env, monkeypatch):  # noqa: F811
    settings, workshop, *_ = env
    assert workshop.decide(workshop.request_module("sqlite3", wait=True).id, False).stage == "rejected"
    blocked = workshop.request_module("socket", wait=True)
    with pytest.raises(ws.WorkshopError, match="blocked"):
        workshop.decide(blocked.id, True)
    with pytest.raises(ws.WorkshopError):
        workshop.clean_copy(blocked.id)
    assert not (settings.data_dir / modules.FILE).exists()


def test_request_whose_approval_isnt_on_record_adds_nothing(env, monkeypatch):  # noqa: F811
    settings, workshop, *_ = env
    task = workshop.request_module("sqlite3", wait=True)
    def full(event, **fields):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(workshop.audit, "record", full)
    with pytest.raises(ws.WorkshopError, match="Nothing was added"):
        workshop.decide(task.id, True)
    assert task.stage == "awaiting" and not (settings.data_dir / modules.FILE).exists()


def test_request_never_replaces_a_damaged_list(env):  # noqa: F811
    settings, workshop, *_ = env
    task = workshop.request_module("sqlite3", wait=True)
    path = settings.data_dir / modules.FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{")
    with pytest.raises(ws.WorkshopError, match="can't be read"):
        workshop.decide(task.id, True)
    assert path.read_text() == "{" and task.stage == "failed"


@pytest.mark.parametrize("name, version", [("../x", "1.0"), ("sqlite3", "1.0"), ("_socket", ""), ("nosuchmodule", ""), ("a b", "1.0"), ("goodlib", "1.0; rm"), ("", "")])
def test_request_for_a_name_that_is_neither_is_refused(env, name, version):  # noqa: F811
    with pytest.raises(ws.WorkshopError):
        env[1].request_module(name, version, wait=True)


def test_request_offers_stand_on_the_flags_of_a_blocked_skill(env):  # noqa: F811
    settings, workshop, *_ = env
    folder = settings.skills_inbox / "pdf_text"
    (folder / "skill.py").write_text("import sqlite3, socket, yaml\n" + (folder / "skill.py").read_text())
    manifest = (folder / "skill.toml").read_text()
    (folder / "skill.toml").write_text(manifest.replace('"pypdf==7.1.1"', '"pypdf==7.1.1", "PyYAML==6.0.2"'))
    found = workshop.propose("pdf_text", wait=True).public()["report"]["findings"]
    offers = {f["request"] for f in found if f.get("request")}
    assert offers == {"sqlite3", "pyyaml==6.0.2"}, found  # nothing for socket, which can't be requested


# ── M5: the server's route ──────────────────────────────────────────────────────────────────


def test_server_starts_a_request_and_takes_the_decision(env):  # noqa: F811
    client, auth, aura = workshop_client(env)
    assert client.post("/v1/modules", json={"name": "sqlite3"}).status_code == 401
    assert client.post("/v1/modules", json={"name": "nosuchmodule"}, headers=auth).status_code == 409
    made = client.post("/v1/modules", json={"name": "sqlite3"}, headers=auth)
    assert made.status_code == 202 and made.json()["kind"] == "module"
    address = f"/v1/tasks/{made.json()['id']}"
    for _ in range(200):
        if client.get(address, headers=auth).json()["stage"] == "awaiting":
            break
        time.sleep(0.02)
    assert client.get(address, headers=auth).json()["diff"] == []
    done = client.post(f"{address}/decision", json={"approve": True}, headers=auth)
    assert done.json()["stage"] == "deployed" and aura.toolbox.workshop.modules.allowed().standard_module("sqlite3")


# ── M6: who writes a skill knows the list ───────────────────────────────────────────────────


def test_brief_of_a_developer_names_every_core_module():
    from aura.developer import workspace
    text = workspace.SKILL_FORMAT
    assert all(f"`{name}`" in text for name in modules.CORE - {"__future__"}) and "`pypdf==7.1.1`" in text and "Workshop" in text


def test_brief_live_skills_are_held_to_the_list_by_the_read_only_check():
    assert "check_imports" in (REPO / "scripts" / "check-live-skills.py").read_text()


# ── Aura's review, 2026-12-18: two findings ─────────────────────────────────────────────────

PYPDF = modules.Allowed(packages={("pypdf", "7.1.1"): ("pypdf",)})


@pytest.mark.parametrize("code", [
    "import pypdf\npypdf._writer.x()\n", "from pypdf import _writer\n_writer.x()\n", "import pypdf._writer\n", "from pypdf._writer import x\n",
    "import pypdf\ngetattr(pypdf, '_writer')\n", "import pypdf\npypdf.generic._writer.x()\n", "from pypdf import _html\n",
    "import collections\ncollections._writer\n"])
def test_imports_a_skills_own_private_name_opens_nothing_in_a_package(tmp_path, code):  # rule 1
    """Its own `_writer`, defined or a file of that name, is no leave to take a package's."""
    found = imports(tmp_path, code, allowed=PYPDF, _writer="def _writer():\n    return 1\n", _html="X = 1\n")
    assert any("private part" in f.message for f in found if f.severity == "red"), found


def test_imports_of_the_skills_own_private_parts_still_pass(tmp_path):
    code = "import helper\nfrom helper import _writer\nimport _tools\n\n\nclass A:\n    def _run(self):\n        return helper._writer() or _writer() or _tools._go()\n\n\nA()._run()\n"
    found = imports(tmp_path, code, helper="def _writer():\n    return 1\n", _tools="def _go():\n    return 1\n")
    assert all(f.severity == "pass" for f in found), found


WHEN, HASH = "2026-12-18T06:51:22+00:00", "ab" * 32
ENTRY = {"imports": ["goodlib"], "licence": "MIT", "sha256": HASH, "approved_at": WHEN}


@pytest.mark.parametrize("standard, packages", [
    ({"sqlite3": {}}, {}), ({"sqlite3": {"approved_at": ""}}, {}), ({"sqlite3": {"approved_at": "yes"}}, {}), ({"sqlite3": {"approved_at": 1}}, {}),
    ({"sqlite3": {"approved_at": "2026-12-18"}}, {}), ({"socket": {"approved_at": WHEN}}, {}), ({"nosuchmodule": {"approved_at": WHEN}}, {}),
    ({}, {"goodlib": {}}), ({}, {"goodlib": {"": ENTRY}}), ({}, {"Good_Lib": {"1.0": ENTRY}}),
    *[({}, {"goodlib": {"1.0": {k: v for k, v in ENTRY.items() if k != lost}}}) for lost in ENTRY],
    *[({}, {"goodlib": {"1.0": {**ENTRY, **bad}}}) for bad in ({"imports": []}, {"imports": [""]}, {"imports": ["os"]}, {"licence": ""}, {"approved_at": "soon"}, {"sha256": 1})]])
def test_tree_an_entry_without_its_whole_approval_counts_for_nothing(tmp_path, standard, packages):  # rule 2
    path = tmp_path / modules.FILE
    path.write_text(text := json.dumps({"standard": standard, "packages": packages}))
    kept = modules.ModuleList(path)
    for attempt in (kept.allowed, lambda: kept.add_standard("sqlite3"), lambda: kept.add_package("goodlib", "2.0", ["goodlib"], "MIT", HASH)):
        with pytest.raises(modules.ModuleListError):
            attempt()
    assert path.read_text() == text


def test_every_test_line_of_a_report_has_the_fields_the_app_reads(env):  # noqa: F811
    """The app reads name, status and detail on each line. One line without detail made it refuse the whole
    audit list, so a requested module's card never showed (2026-12-18)."""
    card = env[1].request_module("sqlite3", wait=True).public()
    note = AuditReport(skill="unslop", tests=[{"name": "field-note audit", "status": "passed"}]).to_dict()
    kept = AuditReport(skill="x", tests=[{"name": "t", "status": "failed", "detail": "why"}]).to_dict()
    for line in [*card["report"]["tests"], *note["tests"], *kept["tests"]]:
        assert all(isinstance(line.get(key), str) for key in ("name", "status", "detail")), line
    assert kept["tests"][0]["detail"] == "why"
