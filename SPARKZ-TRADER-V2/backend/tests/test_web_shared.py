"""The public pages, consent banner and icons in web-shared/ are copied into both websites unchanged
(python scripts/sync_web_shared.py), and the pages link only to pages that exist."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SHARED = ROOT / "web-shared"
SITES = [ROOT / "frontend" / "public", ROOT / "SPARKZ-TRADER-V2" / "frontend" / "public"]
FILES = sorted(p.name for p in SHARED.iterdir() if p.is_file() and p.name != "README.md") if SHARED.exists() else []

pytestmark = pytest.mark.skipif(not SHARED.exists(), reason="web-shared/ is not in this checkout")


@pytest.mark.parametrize("site", SITES, ids=["research-site", "dashboard"])
def test_copies_match_web_shared(site):
    for name in FILES:
        assert (site / name).read_bytes() == (SHARED / name).read_bytes(), \
            f"{site / name} differs from web-shared/{name}: run python scripts/sync_web_shared.py"


def test_pages_link_only_to_existing_pages_and_files():
    known = {"/", "/privacy", "/terms"} | {"/" + n for n in FILES}
    for page in ("privacy.html", "terms.html", "404.html"):
        html = (SHARED / page).read_text()
        for ref in re.findall(r'(?:href|src|content)="(/[^"]*)"', html):
            assert ref in known, f"{page} links to {ref}, which does not exist"
        assert "<title>" in html and 'name="description"' in html and 'property="og:image"' in html


def test_consent_banner_never_loads_analytics_without_a_yes():
    js = (SHARED / "consent.js").read_text()
    # loadAnalytics is called only after the stored choice is "yes" or the Accept button is clicked
    assert js.count("loadAnalytics()") - js.count("function loadAnalytics()") == 2
    assert 'if (v === "yes") loadAnalytics();' in js and 'save("yes"); close(el); loadAnalytics();' in js


def test_one_release_number_everywhere():
    """CHANGELOG.md's latest version is the version of both dashboards, the dashboard server and the research API."""
    import json
    import re as _re
    from app.api.system import RELEASE
    top = _re.search(r"^## \[(\d+\.\d+\.\d+)\]", (ROOT / "CHANGELOG.md").read_text(), _re.M).group(1)
    assert RELEASE == top
    for pkg in (ROOT / "frontend" / "package.json", ROOT / "SPARKZ-TRADER-V2" / "frontend" / "package.json"):
        assert json.loads(pkg.read_text())["version"] == top, pkg
    assert f'version="{top}"' in (ROOT / "backend" / "app" / "main.py").read_text()
    assert f'version="{top}"' in (ROOT / "SPARKZ-TRADER-V2" / "backend" / "app" / "main.py").read_text()
    assert (ROOT / "LICENSE").read_text().startswith("SPARKZ Trader\nCopyright (c) 2026 C-SPARKZ EMPIRE. All rights reserved.")


def test_vercel_serves_every_page():
    """Every research-site page (App.tsx routes) and the public pages have a Vercel rewrite to a real file.
    cleanUrls stays off: with it, rewrites to /index.html answered 404 on the live site."""
    import json
    import re as _re
    cfg = json.loads((ROOT / "vercel.json").read_text())
    assert not cfg.get("cleanUrls")
    rewrites = {r["source"]: r["destination"] for r in cfg["rewrites"]}
    app = (ROOT / "frontend" / "src" / "App.tsx").read_text()
    routes = set(_re.findall(r'<Route path="(/[a-z-]+)"', app))
    assert routes and all(rewrites.get(r) == "/index.html" for r in routes), routes - set(rewrites)
    assert rewrites["/privacy"] == "/privacy.html" and rewrites["/terms"] == "/terms.html"
    v2 = json.loads((ROOT / "SPARKZ-TRADER-V2" / "frontend" / "vercel.json").read_text())
    assert not v2.get("cleanUrls")
    assert {r["source"]: r["destination"] for r in v2["rewrites"]}["/app"] == "/mobile.html"
