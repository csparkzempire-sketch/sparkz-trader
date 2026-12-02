"""
Phone access: your SPARKZ dashboard on your phone from anywhere, through a free Cloudflare tunnel.

  python phone/phone_access.py        (START_SPARKZ.bat runs it when .env has PHONE_ACCESS=on)

It starts `cloudflared tunnel --url http://127.0.0.1:8010` (a Cloudflare "quick tunnel": no account, no router
settings), reads the https://....trycloudflare.com address it prints, saves it in data/phone_link.txt and sends it
to your Telegram. The address changes at every start; Telegram /link always gives the current one.

Safety: it refuses to start unless a dashboard password is set (SPARKZ_DASHBOARD_PASSWORD_HASH from the setup, or
an older plain SPARKZ_DASHBOARD_PASSWORD of at least 10 characters): on the internet every
dashboard page and button asks for that password. The MT5 bridge never goes through the tunnel.

cloudflared: found on PATH, or in tools/cloudflared.exe; if missing (or the saved copy is damaged: an interrupted
download, a file blocked by antivirus), it is downloaded from Cloudflare's GitHub releases into tools/ and checked
(a real Windows program of several MB) before it is used. Any failure to start it is explained, never a traceback.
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
MIN_EXE_BYTES = 5_000_000          # cloudflared.exe is about 50-60 MB; anything tiny is an error page or a cut download
HELP = ("If this keeps happening:\n"
        "  1. Your antivirus may block cloudflared.exe: allow it, or\n"
        "  2. install it yourself: open Command Prompt and run   winget install --id Cloudflare.cloudflared\n"
        "     (or download cloudflared-windows-amd64.exe from https://github.com/cloudflare/cloudflared/releases/latest,\n"
        "     rename it cloudflared.exe and put it in the SPARKZ-TRADER-V2\\tools folder),\n"
        "  then start SPARKZ again.")


def load_env(path: Path = ROOT / ".env", environ=os.environ) -> None:
    sys.path.insert(0, str(ROOT / "bridge"))
    from mt5_bridge import load_env as _load          # the same reader the bridge uses
    _load(str(path), environ)


def check_password(environ=os.environ) -> str | None:
    if environ.get("SPARKZ_DASHBOARD_PASSWORD_HASH", "").startswith("pbkdf2_sha256$"):
        return None                                   # SETUP_SPARKZ.bat checked its length before hashing it
    pw = environ.get("SPARKZ_DASHBOARD_PASSWORD", "")
    if len(pw) < MIN_PASSWORD:
        return (f"Phone access needs a dashboard password of at least {MIN_PASSWORD} characters "
                "(SETUP_SPARKZ.bat asks for it). Without it anyone with the link could use your dashboard.")
    return None


def valid_exe(path: Path) -> bool:
    """A complete Windows program: big enough and starting with the 'MZ' header."""
    try:
        if path.stat().st_size < MIN_EXE_BYTES:
            return False
        with open(path, "rb") as f:
            return f.read(2) == b"MZ"
    except OSError:
        return False


def find_cloudflared(log=print, fetch=None) -> str:
    on_path = shutil.which("cloudflared")
    if on_path:
        return on_path
    for c in (TOOLS / "cloudflared.exe", TOOLS / "cloudflared"):
        if c.exists():
            if c.suffix != ".exe" or valid_exe(c):
                return str(c)
            log(f"{c} is damaged or incomplete: removing it and downloading it again.")
            try:
                c.unlink()
            except OSError:
                raise SystemExit(f"{c} is damaged and cannot be removed (in use or blocked by antivirus). "
                                 "Delete it by hand, then start SPARKZ again.\n" + HELP)
    if os.name != "nt":
        raise SystemExit("cloudflared not found: install it (https://developers.cloudflare.com/cloudflare-one/"
                         "connections/connect-networks/downloads/)")
    TOOLS.mkdir(exist_ok=True)
    dest, part = TOOLS / "cloudflared.exe", TOOLS / "cloudflared.exe.part"
    log("Downloading cloudflared from Cloudflare's GitHub releases (once, about 60 MB) ...")
    try:
        (fetch or urllib.request.urlretrieve)(DOWNLOAD, part)
    except Exception as e:
        raise SystemExit(f"Could not download cloudflared ({type(e).__name__}: {e}).\n" + HELP)
    if not valid_exe(part):
        try:
            part.unlink()
        except OSError:
            pass
        raise SystemExit("The cloudflared download is incomplete or was blocked.\n" + HELP)
    os.replace(part, dest)
    return str(dest)


def start_problem(e: OSError, exe: str) -> str:
    """Plain words for a cloudflared that Windows refuses to start."""
    code = getattr(e, "winerror", None)
    if code == 225:
        why = "Windows Defender / your antivirus blocked cloudflared.exe."
    elif code == 193:
        why = "cloudflared.exe is damaged (not a complete Windows program)."
    elif code == 5:
        why = "Windows refused access to cloudflared.exe (antivirus or permissions)."
    elif code == 2 or isinstance(e, FileNotFoundError):
        why = "cloudflared.exe was not found (removed by antivirus?)."
    else:
        why = f"cloudflared could not start ({type(e).__name__}: {e})."
    if Path(exe).parent == TOOLS:
        try:
            Path(exe).unlink()
            why += " The saved copy was removed: the next start downloads a fresh one."
        except OSError:
            pass
    return why + "\n" + HELP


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
    try:
        proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                encoding="utf-8", errors="replace")
    except OSError as e:
        raise SystemExit(start_problem(e, exe))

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
