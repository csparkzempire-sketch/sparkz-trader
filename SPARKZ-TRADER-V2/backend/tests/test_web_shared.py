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
