"""Fails when a website's source or built files contain something that looks like a secret.

Anything in a browser bundle is public: API keys, bot tokens and passwords must stay on the server (.env). This scans
  1. src/ and the .env* files of the frontend for VITE_* variables whose names suggest a secret (VITE_ variables are
     copied into the bundle at build time), and
  2. the built files (dist/) for well-known secret formats.

Usage (from a frontend folder, after npm run build):  python3 path/to/scripts/check_frontend_secrets.py ."""

from __future__ import annotations

import re
import sys
from pathlib import Path

PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "Telegram bot token": re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b"),
    "Anthropic API key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "OpenAI API key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "Stripe secret key": re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{20,}\b"),
}
SECRET_VITE = re.compile(r"\bVITE_[A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE|API_KEY|ACCESS_KEY)[A-Z0-9_]*\b")
TEXT = {".js", ".mjs", ".css", ".html", ".json", ".txt", ".xml", ".svg", ".map", ".ts", ".tsx", ".jsx", ".webmanifest"}


def scan(root: Path) -> list[str]:
    problems: list[str] = []
    for folder in ("src",):
        for f in (root / folder).rglob("*"):
            if f.is_file() and f.suffix in TEXT:
                for m in SECRET_VITE.finditer(f.read_text(errors="ignore")):
                    problems.append(f"{f.relative_to(root)}: {m.group(0)} would be copied into the public bundle")
    for f in root.glob(".env*"):
        if f.is_file() and f.name != ".env.example":
            for line in f.read_text(errors="ignore").splitlines():
                m = SECRET_VITE.search(line.split("=", 1)[0])
                if m:
                    problems.append(f"{f.name}: {m.group(0)} would be copied into the public bundle")
    dist = root / "dist"
    if dist.exists():
        for f in dist.rglob("*"):
            if f.is_file() and f.suffix in TEXT:
                text = f.read_text(errors="ignore")
                for name, rx in PATTERNS.items():
                    if rx.search(text):
                        problems.append(f"{f.relative_to(root)}: looks like a {name}")
    return problems


def main(argv: list[str]) -> int:
    root = Path(argv[1] if len(argv) > 1 else ".").resolve()
    problems = scan(root)
    for p in problems:
        print("SECRET CHECK:", p)
    print(f"secret check: {'FAILED' if problems else 'ok'} ({root.name})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
