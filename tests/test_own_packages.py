"""The Continuous Audit also checks the packages Aura itself runs on (Aura's audit, 2026-12-23).

They run on the Mac outside any sandbox, and until now nothing looked at them again after install.
They are read from the running Python, not from uv.lock. Offline: OSV is a stand-in, and no test
writes a lock file or installs anything."""
import json

import httpx
from test_governor import osv

from aura.audit import ALERTS, AuditLog
from aura.governor.continuous import DEEP, QUICK, ContinuousAudit, installed_packages

OWN = [("fastapi", "0.115.0"), ("urllib3", "1.26.4")]


class NoSkills:
    def scan(self):
        return []

    def approvals(self):
        return {}


def audit_of(tmp_path, client, own):
    log = AuditLog(tmp_path / "audit.jsonl")
    return ContinuousAudit(NoSkills(), log, tmp_path / "data" / "continuous_audit.json", client=client, own=own), log


def events(log, name):
    return [row for row in log.entries() if row["event"] == name]


def test_what_is_checked_is_what_this_python_has_installed():
    import importlib.metadata
    packages = installed_packages()
    names = [name for name, _ in packages]
    assert ("httpx", httpx.__version__) in packages and len(packages) > 50 and names == sorted(names)
    assert all(name == name.lower() and "_" not in name and version for name, version in packages)  # as the index names them
    # Installed from a folder or a URL: no index entry to ask about, and the name may be another project's there.
    direct = {dist.metadata["Name"].lower().replace("_", "-") for dist in importlib.metadata.distributions() if dist.read_text("direct_url.json")}
    assert "aura" in direct and not direct & set(names)


def test_every_pass_asks_about_auras_own_packages_and_shows_what_is_found(tmp_path):
    client, seen = osv({"urllib3": ["GHSA-aaaa", "PYSEC-1", "PYSEC-2", "PYSEC-3", "PYSEC-4", "PYSEC-5", "PYSEC-6"]})
    audit, log = audit_of(tmp_path, client, lambda: OWN)
    state = audit.run(QUICK)
    assert [q["package"]["name"] for q in seen[0]] == ["fastapi", "urllib3"] and seen[0][1]["version"] == "1.26.4"
    own = state["own"]
    assert (own["checked"], own["error"]) == (2, None) and own["at"]
    assert own["vulnerable"] == [{"name": "urllib3", "version": "1.26.4", "count": 7, "ids": ["GHSA-aaaa", "PYSEC-1", "PYSEC-2", "PYSEC-3", "PYSEC-4"]}]
    (said,) = events(log, "continuous_audit_own")
    assert (said["packages"], said["vulnerable"], said["new"], said["names"]) == (2, 1, ["urllib3 1.26.4"], ["urllib3 1.26.4"])
    assert events(log, "continuous_audit_own_flagged")[0]["packages"] == ["urllib3 1.26.4"]  # an alert of its own in the Observer
    assert {"continuous_audit_own_flagged", "continuous_audit_own_failed"} <= ALERTS
    assert json.loads((tmp_path / "data" / "continuous_audit.json").read_text())["own"]["checked"] == 2  # kept across restarts
    audit.run(DEEP)  # the daily pass asks again; what was already known is not new, and not alerted, twice
    assert events(log, "continuous_audit_own")[-1]["new"] == [] and events(log, "continuous_audit_own")[-1]["kind"] == "deep"
    assert len(events(log, "continuous_audit_own_flagged")) == 1
    assert events(log, "skill_flagged") == []  # nothing is switched off by it: there is no skill to unload


def test_the_skills_are_checked_first_and_the_own_check_follows_on_every_way_out(tmp_path):
    client, _ = osv({})
    audit, log = audit_of(tmp_path, client, lambda: OWN)
    audit.run(DEEP)
    order = [row["event"] for row in log.entries() if row["event"].startswith("continuous_audit")]
    assert order == ["continuous_audit", "continuous_audit_own"]  # never ahead of the skills' own check

    class Broken(NoSkills):
        def approvals(self):
            raise RuntimeError("the approvals can't be read")

    class OneSkill:
        name, status, digest, flag, path, manifest = "pdf_text", "approved", "d", None, tmp_path, {}

    broken = Broken()
    broken.scan = lambda: [OneSkill()]
    audit2 = ContinuousAudit(broken, log, tmp_path / "data2" / "continuous_audit.json", client=client, own=lambda: OWN)
    state = audit2.run(QUICK)
    assert "RuntimeError" in state["last_error"] and state["own"]["checked"] == 2  # the skills' check failed; Aura's own was still looked at


def test_a_clean_answer_clears_what_was_found_and_an_unknown_clears_nothing(tmp_path):
    answer = {"now": {"urllib3": ["GHSA-aaaa"]}}
    own = {"now": OWN}

    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(answer["now"], Exception):
            raise answer["now"]
        queries = json.loads(request.content)["queries"]
        return httpx.Response(200, json={"results": [{"vulns": [{"id": i} for i in answer["now"].get(q["package"]["name"], [])]} for q in queries]})

    audit, log = audit_of(tmp_path, lambda: httpx.Client(transport=httpx.MockTransport(handler)), lambda: own["now"])
    assert len(audit.run(QUICK)["own"]["vulnerable"]) == 1
    answer["now"] = httpx.ConnectError("offline")
    state = audit.run(QUICK)["own"]
    assert len(state["vulnerable"]) == 1 and state["checked"] == 2 and "ConnectError" in state["error"]  # the last answer stands
    assert events(log, "continuous_audit_own_failed")[0]["error"].startswith("ConnectError")
    answer["now"], own["now"] = {}, []  # nothing could be listed: that is an unknown too, never "none is vulnerable"
    state = audit.run(QUICK)["own"]
    assert len(state["vulnerable"]) == 1 and state["checked"] == 2 and "no installed packages" in state["error"]
    own["now"] = OWN
    state = audit.run(QUICK)["own"]
    assert state["vulnerable"] == [] and state["error"] is None


def test_the_own_check_never_raises_whatever_the_state_file_holds_or_refuses(tmp_path, monkeypatch):
    client, _ = osv({})
    audit, _ = audit_of(tmp_path, client, lambda: OWN)
    audit.state_path.parent.mkdir(parents=True)
    audit.state_path.write_text(json.dumps({"own": "not a record", "last_quick": None}))
    assert audit.run(QUICK)["own"]["checked"] == 2  # a damaged record is read as none

    def listing_fails():
        raise OSError("the environment can't be listed")
    audit2, log2 = audit_of(tmp_path / "two", client, listing_fails)
    state = audit2.run(QUICK)
    assert "OSError" in state["own"]["error"] and state["last_quick"] and events(log2, "continuous_audit")

    audit3, _ = audit_of(tmp_path / "three", client, lambda: OWN)
    saves = {"n": 0}
    real = audit3._save

    def save(**changes):
        saves["n"] += 1
        if "own" in changes:
            raise OSError("the disk is full")
        real(**changes)
    monkeypatch.setattr(audit3, "_save", save)
    assert audit3.run(QUICK)["last_quick"]  # the skills' pass is recorded; the own check's failed save ends nothing


def test_without_a_reader_nothing_about_auras_own_packages_is_asked(tmp_path):
    client, seen = osv({})
    audit, log = audit_of(tmp_path, client, None)
    assert audit.run(QUICK)["own"] is None and seen == [] and events(log, "continuous_audit_own") == []


def test_auras_toolbox_gives_the_audit_the_running_pythons_packages(settings):
    from conftest import make_aura
    aura, _ = make_aura(settings)
    assert aura.toolbox.continuous.own is installed_packages  # no file is read or written for it
