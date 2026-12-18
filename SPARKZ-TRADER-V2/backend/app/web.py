"""Website plumbing for the dashboard server: HTTPS, security and cache headers, robots.txt and sitemap.xml.

HTTPS: on your own PC or home network the dashboard stays plain http://127.0.0.1:8010 (the MT5 bridge and the browser
use it locally). When SPARKZ is reached through a public proxy (the Cloudflare tunnel, a VPS reverse proxy, a host
such as Render), the proxy says which scheme the visitor used in X-Forwarded-Proto: a visitor on plain http is
redirected to https, and https answers carry Strict-Transport-Security so browsers keep using https.
FORCE_HTTPS=off turns the redirect off."""

from __future__ import annotations

import ipaddress
import os

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

PUBLIC_PAGES = ("privacy", "terms")       # what search engines may index: the dashboard and phone app are private
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}
HSTS = "max-age=31536000; includeSubDomains"


def is_local_host(host: str) -> bool:
    """localhost, loopback, private LAN addresses and *.local names: plain http is fine there."""
    h = (host or "").strip().lower()
    if h.startswith("["):
        h = h[1:h.find("]")] if "]" in h else h[1:]
    elif h.count(":") == 1:
        h = h.split(":")[0]
    if h in ("", "localhost") or h.endswith(".local") or h.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def _proto(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return fwd or request.url.scheme


def https_redirect(request: Request) -> Response | None:
    """A redirect to the https address when a public proxy reports the visitor came over plain http."""
    if (os.getenv("FORCE_HTTPS") or "on").strip().lower() in ("off", "0", "false", "no"):
        return None
    fwd = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    host = request.headers.get("host", "")
    if fwd != "http" or is_local_host(host) or request.method not in ("GET", "HEAD"):
        return None
    return RedirectResponse(str(request.url.replace(scheme="https", netloc=host)), status_code=308)


def add_headers(request: Request, response: Response) -> Response:
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    if _proto(request) == "https" and not is_local_host(request.headers.get("host", "")):
        response.headers.setdefault("Strict-Transport-Security", HSTS)
    p = request.url.path
    if p.startswith("/assets/"):                    # file names carry a content hash: safe to keep for a year
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif p.startswith("/icons/") or p in ("/og-image.png", "/favicon.svg", "/favicon-32.png", "/apple-touch-icon.png"):
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    return response


def base_url(request: Request) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "127.0.0.1"
    return f"{_proto(request)}://{host}".rstrip("/")


def robots_txt(request: Request) -> str:
    return ("User-agent: *\n"
            "Allow: /privacy\nAllow: /terms\nAllow: /og-image.png\nAllow: /site.css\nAllow: /favicon\n"
            "Disallow: /\n\n"
            f"Sitemap: {base_url(request)}/sitemap.xml\n")


def sitemap_xml(request: Request, lastmod: str = "2026-12-18") -> str:
    b = base_url(request)
    urls = "".join(f"  <url><loc>{b}/{p}</loc><lastmod>{lastmod}</lastmod></url>\n" for p in PUBLIC_PAGES)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n")
