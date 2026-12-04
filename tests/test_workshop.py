"""The Workshop reads a library's documentation (the Web Reader, spec firecrawl-web-reader-design.md T8)."""

from __future__ import annotations


def test_docs_url_prefers_documentation_then_home_and_only_https():
    from aura.governor.provenance import docs_url

    assert docs_url({"project_urls": {"Source": "https://github.com/psf/requests",
                                      "Documentation": "https://requests.readthedocs.io"}}) == "https://requests.readthedocs.io"
    assert docs_url({"project_urls": {"Homepage": "https://example.org"}, "docs_url": None}) == "https://example.org"
    assert docs_url({"project_urls": {"Documentation": "http://insecure.example"}}) == ""
    assert docs_url({"project_urls": None, "home_page": "https://home.example"}) == "https://home.example"
    assert docs_url({}) == ""


def test_check_library_names_the_docs_to_read_with_read_page(monkeypatch):
    from aura.governor.provenance import PackageReport
    from aura.tools import workshop as ws

    report = PackageReport(name="requests", version="2.32.3", age_days=5000, releases=150, has_wheel=True,
                           docs_url="https://requests.readthedocs.io")
    monkeypatch.setattr(ws, "check_package", lambda name, version=None: report)
    [check] = [t for t in ws.workshop_tools(workshop=None) if t.name == "check_library"]
    text = check.invoke({"name": "requests"})
    assert "Documentation: https://requests.readthedocs.io" in text and "read_page" in text
