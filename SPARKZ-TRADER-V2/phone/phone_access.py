"""
Phone access: your SPARKZ dashboard on your phone from anywhere, through a free Cloudflare tunnel.

  python phone/phone_access.py        (START_SPARKZ.bat runs it when .env has PHONE_ACCESS=on)

It starts `cloudflared tunnel --url http://127.0.0.1:8010` (a Cloudflare "quick tunnel": no account, no router
settings), reads the https://....trycloudflare.com address it prints, saves it in data/phone_link.txt and sends it
to your Telegram. The address changes at every start; Telegram /link always gives the current one.

Safety: it refuses to start unless SPARKZ_DASHBOARD_PASSWORD is set (at least 10 characters): on the internet every
dashboard page and button asks for that password. The MT5 bridge never goes through the tunnel.

cloudflared: found on PATH, or in tools/cloudflared.exe; if missing, it is downloaded once from Cloudflare's GitHub
releases into tools/.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_FILE = ROOT / "data" / "phone_link.txt"
TOOLS = ROOT / "tools"
DOWNLOAD = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
MIN_PASSWORD = 10


def load_env(path: Path = ROOT / ".env", environ=os.environ) -> None:
    sys.path.insert(0, str(ROOT / "bridge"))
    from mt5_bridge import load_env as _load          # the same reader the bridge uses
    _load(str(path), environ)


def check_password(environ=os.environ) -> str | None:
    pw = environ.get("SPARKZ_DASHBOARD_PASSWORD", "")
    if len(pw) < MIN_PASSWORD:
        return (f"Phone access needs a dashboard password of at least {MIN_PASSWORD} characters "
                "(SETUP_SPARKZ.bat asks for it). Without it anyone with the link could use your dashboard.")
    return None


def find_cloudflared(log=print) -> str:
    for c in (shutil.which("cloudflared"), TOOLS / "cloudflared.exe", TOOLS / "cloudflared"):
        if c and Path(c).exists():
            return str(c)
    if os.name != "nt":
        raise SystemExit("cloudflared not found: install it (https://developers.cloudflare.com/cloudflare-one/"
                         "connections/connect-networks/downloads/)")
    TOOLS.mkdir(exist_ok=True)
    dest = TOOLS / "cloudflared.exe"
    log("Downloading cloudflared from Cloudflare's GitHub releases (once) ...")
    urllib.request.urlretrieve(DOWNLOAD, dest)
    return str(dest)


def telegram(text: str, environ=os.environ) -> None:
    token, chat = environ.get("TELEGRAM_BOT_TOKEN", "").strip(), environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return
    data = json.dumps({"chat_id": chat, "text": text, "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:                            # never print the URL (it holds the token)
        print(f"Telegram: could not send the link ({type(e).__name__})")


def save_link(link: str) -> None:
    LINK_FILE.parent.mkdir(parents=True, exist_ok=True)
    LINK_FILE.write_text(link)


def clear_link() -> None:
    try:
        LINK_FILE.unlink()
    except FileNotFoundError:
        pass


def watch(lines, on_link) -> str | None:
    """Reads cloudflared's output until its address appears; returns it (and keeps nothing else)."""
    for line in lines:
        m = URL_RE.search(line)
        if m:
            on_link(m.group(0))
            return m.group(0)
    return None


def main() -> None:
    load_env()
    why = check_password()
    if why:
        raise SystemExit(why)
    exe = find_cloudflared()
    port = os.environ.get("SPARKZ_PORT", "8010")
    print(f"Opening phone access to http://127.0.0.1:{port} ...")
    proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)

    def found(link: str) -> None:
        save_link(link)
        print(f"\nThe SPARKZ phone app: {link}/app   (full dashboard: {link})\n(it asks for your dashboard "
              "password; Telegram /link gives this address any time)\n")
        telegram(f"📱 SPARKZ phone app: {link}/app\nFull dashboard: {link}\nIt asks for your dashboard password. "
                 "Open the app link and choose \"Install app\" / \"Add to Home Screen\". The address changes each "
                 "time SPARKZ starts: send /link for the current one.")
    try:
        if watch(proc.stdout, found) is None:
            print("cloudflared stopped before giving an address.")
        for _ in proc.stdout:                         # keep the tunnel's output flowing while it runs
            pass
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
    finally:
        clear_link()
        print("Phone access closed.")


if __name__ == "__main__":
    main()
