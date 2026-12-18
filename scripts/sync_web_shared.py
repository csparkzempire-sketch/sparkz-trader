"""Copies web-shared/* (public pages, consent banner, icons, social image) into both sites' public/ folders.

Run from anywhere: python scripts/sync_web_shared.py"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web-shared"
TARGETS = [ROOT / "frontend" / "public", ROOT / "SPARKZ-TRADER-V2" / "frontend" / "public"]


def shared_files() -> list[Path]:
    return sorted(p for p in SRC.iterdir() if p.is_file() and p.name != "README.md")


def main() -> None:
    for t in TARGETS:
        t.mkdir(parents=True, exist_ok=True)
        for f in shared_files():
            shutil.copyfile(f, t / f.name)
        print(f"copied {len(shared_files())} files into {t.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
