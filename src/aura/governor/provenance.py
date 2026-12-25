"""Inquiry, backed by data: where a package comes from and what is known about it.

Every answer comes from PyPI's JSON API, the OSV vulnerability database, or a fixed rule. Anything
unknown can only make the verdict worse, never better.
"""

from __future__ import annotations

import difflib
import platform
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from aura.governor import Finding

# Typosquat targets: widely used packages whose near-misspellings are a known attack vector.
POPULAR = """
requests urllib3 numpy pandas scipy matplotlib pillow pyyaml setuptools wheel pip six certifi
idna charset-normalizer python-dateutil pytz attrs packaging jinja2 markupsafe click colorama
cryptography pycparser cffi boto3 botocore s3transfer jmespath awscli protobuf grpcio pydantic
fastapi starlette uvicorn httpx httpcore anyio sniffio h11 typing-extensions tqdm rich lxml
beautifulsoup4 soupsieve openpyxl xlrd pypdf pdfminer-six reportlab sqlalchemy psycopg2 pymysql
redis celery flask django werkzeug itsdangerous gunicorn aiohttp multidict yarl frozenlist
scikit-learn torch tensorflow keras transformers tokenizers huggingface-hub safetensors regex
nltk spacy networkx sympy statsmodels seaborn plotly bokeh pytest coverage tomli toml docutils
markdown pygments selenium playwright paramiko pexpect psutil watchdog pyjwt oauthlib websockets
""".split()


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass
class PackageReport:
    name: str
    version: str
    findings: list[Finding] = field(default_factory=list)
    age_days: int | None = None
    releases: int | None = None
    has_wheel: bool | None = None
    vulns: list[str] = field(default_factory=list)
    licence: str = ""  # as the index states it for this version
    docs_url: str = ""  # the project's documentation (PyPI metadata), for read_page; not a check

    def summary(self) -> str:
        facts = []
        if self.age_days is not None:
            facts.append(f"{self.age_days // 365} years on PyPI" if self.age_days >= 365 else f"{self.age_days} days on PyPI")
        if self.releases is not None:
            facts.append(f"{self.releases} releases")
        if self.has_wheel is not None:
            facts.append("ready-built package" if self.has_wheel else "no ready-built package")
        if self.licence:
            facts.append(f"licence {self.licence}")
        problems = [f.message for f in self.findings if f.severity in ("yellow", "red")]
        return f"{self.name}=={self.version}: " + ", ".join(facts) + (" | " + "; ".join(problems) if problems else "")


def typosquat_of(name: str) -> str | None:
    n = normalize(name)
    if n in POPULAR:
        return None
    close = difflib.get_close_matches(n, POPULAR, n=1, cutoff=0.85)
    return close[0] if close else None


def docs_url(info: dict) -> str:
    """The documentation address a project publishes on PyPI (https only), else its home page."""
    urls = info.get("project_urls") if isinstance(info.get("project_urls"), dict) else {}
    ranked = sorted(urls.items(), key=lambda kv: (0 if "doc" in str(kv[0]).lower() else 1 if "home" in str(kv[0]).lower() else 2))
    for _, url in [*ranked, ("docs_url", info.get("docs_url")), ("home_page", info.get("home_page"))]:
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return ""


# The licences the user allows (2026-12-17): MIT, BSD, Apache 2.0, ISC and Python's own, by each way PyPI names one.
PERMISSIVE = {"mit", "bsd-2-clause", "bsd-3-clause", "0bsd", "apache-2.0", "isc", "psf-2.0", "python-2.0"}
PERMISSIVE_CLASSES = {"MIT License", "BSD License", "Apache Software License", "ISC License (ISCL)", "Python Software Foundation License"}
PERMISSIVE_NAMES = PERMISSIVE | {"mit license", "the mit license", "bsd", "bsd license", "new bsd license", "apache 2.0", "apache license 2.0",
                                 "apache license, version 2.0", "isc license", "psf", "python software foundation license"}


def licence_of(info: dict) -> tuple[str, bool]:
    """The licence a package states, and whether it is a permissive one. PyPI has three places for it, and the
    most exact one that is filled in counts: the expression, the classifiers, the free text."""
    expression = str(info.get("license_expression") or "").strip()
    if expression:
        return expression[:200], _permits(re.findall(r"[()]|[^\s()]+", expression))
    marks = [str(c).split(" :: ") for c in info.get("classifiers") or [] if str(c).startswith("License ::")]
    classes = [parts[-1] for parts in marks if parts[-1] not in ("License", "OSI Approved")]
    if classes:
        return ", ".join(classes)[:200], set(classes) <= PERMISSIVE_CLASSES
    text = " ".join(str(info.get("license") or "").split())
    return text[:200], text.lower() in PERMISSIVE_NAMES


def _permits(words: list[str]) -> bool:
    """An SPDX expression: of `A OR B` one permissive licence is enough, of `A AND B` each must be. Whatever
    isn't understood permits nothing."""
    def either() -> bool:
        ok = both()
        while words and words[0].upper() == "OR":
            words.pop(0)
            ok = both() or ok
        return ok

    def both() -> bool:
        ok = one()
        while words and words[0].upper() == "AND":
            words.pop(0)
            ok = one() and ok
        return ok

    def one() -> bool:
        word = words.pop(0)
        if word != "(":
            if word == ")" or word.upper() in ("AND", "OR", "WITH"):
                raise ValueError(word)
            return word.lower() in PERMISSIVE
        ok = either()
        if words.pop(0) != ")":
            raise ValueError("unclosed")
        return ok

    try:
        return either() and not words
    except (IndexError, ValueError, RecursionError):
        return False


def check_package(name: str, version: str | None = None, client: httpx.Client | None = None) -> PackageReport:
    """Every rule in the Governor's provenance table, for one package version."""
    http = client or httpx.Client(timeout=15)
    report = PackageReport(name=normalize(name), version=version or "")
    add = report.findings.append
    if lookalike := typosquat_of(name):
        add(Finding("provenance", "red", f"'{name}' is one edit away from the popular '{lookalike}' (possible typosquat)"))

    r = http.get(f"https://pypi.org/pypi/{normalize(name)}/json")
    if r.status_code == 404:
        add(Finding("provenance", "red", f"'{name}' does not exist on PyPI"))
        return report
    r.raise_for_status()
    data = r.json()
    report.version = version = version or data["info"]["version"]
    report.docs_url = docs_url(data.get("info") or {})
    releases = {v: files for v, files in data["releases"].items() if files}
    if version not in releases:
        add(Finding("provenance", "red", f"version {version} of '{name}' is not on PyPI"))
        return report

    uploads = [f["upload_time_iso_8601"] for files in releases.values() for f in files]
    first = min(datetime.fromisoformat(u.replace("Z", "+00:00")) for u in uploads)
    report.age_days = (datetime.now(timezone.utc) - first).days
    report.releases = len(releases)
    report.has_wheel = any(f["packagetype"] == "bdist_wheel" for f in releases[version])
    if not report.has_wheel:
        add(Finding("provenance", "red", f"{name} {version} has no ready-built package: installing it would run its own setup code"))
    if report.age_days < 90 or report.releases < 3:
        add(Finding("provenance", "yellow", f"young project: first release {report.age_days} days ago, {report.releases} releases"))
    if any(f.get("yanked") for f in releases[version]):
        add(Finding("provenance", "red", f"{name} {version} was withdrawn (yanked) by its maintainers"))

    info = data.get("info") or {}
    if info.get("version") != version:  # the index's main page describes the newest version, and a licence can change
        r = http.get(f"https://pypi.org/pypi/{normalize(name)}/{version}/json")
        r.raise_for_status()
        info = r.json().get("info") or {}
    report.licence, permissive = licence_of(info)
    if not permissive:
        add(Finding("provenance", "red", f"{name} {version} has a licence that isn't allowed" if report.licence
                    else f"{name} {version} states no licence that can be read", report.licence))

    osv = http.post("https://api.osv.dev/v1/query",
                    json={"package": {"name": normalize(name), "ecosystem": "PyPI"}, "version": version})  # fmt: skip
    osv.raise_for_status()
    report.vulns = [v["id"] for v in osv.json().get("vulns", [])]
    if report.vulns:
        add(Finding("provenance", "red", f"{len(report.vulns)} known vulnerabilities in {name} {version}",
                    ", ".join(report.vulns[:5])))  # fmt: skip
    if not [f for f in report.findings if f.severity in ("yellow", "red")]:
        add(Finding("provenance", "pass", report.summary()))
    return report


def linux_machine(reported: str | None = None) -> str:
    """This machine's architecture as Linux and package files name it. Docker runs containers of the
    machine's own kind: ARM on an Apple Silicon Mac (which calls itself arm64), x86-64 on most PCs
    (AMD64 to Windows). A name not known here is kept as it is, and one that can't be told is
    "unknown": no ready-built file carries either, so only files without compiled code can be chosen."""
    name = (reported or platform.machine()).lower()
    return {"arm64": "aarch64", "amd64": "x86_64"}.get(name, name) or "unknown"


# What the resolver resolves for and what the choosers may pick (needs.py, module_audit.py). A file's
# hash is in what the user approves, so an approval names files of one architecture: on another kind
# of machine they can't be installed, and nothing here makes them fit. (The approved-modules list
# keeps one hash for a name and version, so a data folder brought from a machine of another kind has
# to have its compiled packages approved again there: built with the export, Windows design W2.)
MACHINE = linux_machine()


def for_machine(platform_tag: str) -> bool:
    """Whether a file's platform tag (which may name several, joined by dots) is a ready-built Linux
    file for this machine: each whole name is compared, so "ppc64" is not "ppc64le"."""
    return any(part.startswith("manylinux") and part.endswith(f"_{MACHINE}") for part in platform_tag.split("."))


def same_machine(docker_platform: str) -> bool:
    """Whether an image's own platform, as Docker reports it ("linux/arm64"), is this machine's."""
    return linux_machine(docker_platform.rpartition("/")[2] or "unknown") == MACHINE


def resolve(requirements: list[str], uv: str | None = None, python: str = "3.12",
            constraints: list[str] | None = None) -> list[tuple[str, str]]:
    """Every package the requirements pull in (indirect ones too), for the sandbox's Linux image.
    Uses ready-built package metadata only (--no-build), so no package code runs. `constraints` aren't
    asked for: they hold a package to one version where something else pulls it in."""
    if not requirements:
        return []
    uv = uv or shutil.which("uv") or str(Path("~/.local/bin/uv").expanduser())
    command = [uv, "pip", "compile", "-", "--no-build", "--python-version", python,
               "--python-platform", f"{MACHINE}-manylinux_2_28", "--no-header", "--no-annotate", "-q"]  # fmt: skip
    with tempfile.NamedTemporaryFile("w", suffix=".txt") as held:
        if constraints:
            held.write("\n".join(constraints))
            held.flush()
            command += ["--constraint", held.name]
        out = subprocess.run(command, input="\n".join(requirements), capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise ValueError(out.stderr.strip()[-400:] or "dependencies could not be resolved")
    pins = []
    for line in out.stdout.splitlines():
        if "==" in line and not line.startswith("#"):
            name, version = line.split(";")[0].strip().split("==")
            pins.append((normalize(name), version))
    return pins
