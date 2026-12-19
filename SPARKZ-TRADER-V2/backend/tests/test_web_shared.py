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
    """sparkz-trader.vercel.app is the SPARKZ front door (site/ + web-shared/): it serves its pages, sends the old
    research-site addresses home, and cleanUrls stays off (with it, rewrites to .html files answered 404)."""
    import json
    cfg = json.loads((ROOT / "vercel.json").read_text())
    assert not cfg.get("cleanUrls")
    assert cfg["buildCommand"] == "node scripts/build_site.mjs" and cfg["outputDirectory"] == "site-dist"
    rewrites = {r["source"]: r["destination"] for r in cfg["rewrites"]}
    assert rewrites == {"/privacy": "/privacy.html", "/terms": "/terms.html"}
    redirects = {r["source"]: r["destination"] for r in cfg["redirects"]}
    assert redirects["/overview"] == "/" and redirects["/api/(.*)"] == "/"
    page = (ROOT / "site" / "index.html").read_text()
    for ref in ("/config.js", "/launcher.js", "/consent.js", "/site.css", "/privacy", "/terms", "/og-image.png"):
        assert ref in page
    v2 = json.loads((ROOT / "SPARKZ-TRADER-V2" / "frontend" / "vercel.json").read_text())
    assert not v2.get("cleanUrls")
    assert {r["source"]: r["destination"] for r in v2["rewrites"]}["/app"] == "/mobile.html"


def test_front_door_build(tmp_path):
    """scripts/build_site.mjs puts the pages, icons and a config.js with a clean https address into site-dist/."""
    import os
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    env = dict(os.environ, SPARKZ_SERVER_URL="https://Sparkz.Example.com/", SITE_URL="https://front.example.com")
    subprocess.run(["node", str(ROOT / "scripts" / "build_site.mjs")], check=True, env=env, capture_output=True)
    out = ROOT / "site-dist"
    assert (out / "config.js").read_text() == 'window.SPARKZ_SERVER = "https://sparkz.example.com";\n'
    for name in ("index.html", "launcher.js", "privacy.html", "terms.html", "404.html", "consent.js", "og-image.png"):
        assert (out / name).is_file(), name
    assert "<loc>https://front.example.com/privacy</loc>" in (out / "sitemap.xml").read_text()
    env["SPARKZ_SERVER_URL"] = "javascript:alert(1)"                  # anything but an https address is ignored
    subprocess.run(["node", str(ROOT / "scripts" / "build_site.mjs")], check=True, env=env, capture_output=True)
    assert (out / "config.js").read_text() == 'window.SPARKZ_SERVER = "";\n'
