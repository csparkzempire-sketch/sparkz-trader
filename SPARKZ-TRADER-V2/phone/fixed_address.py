"""
Fixed address: SPARKZ at your own permanent https address (e.g. https://sparkz.yourdomain.com), once.

  python phone/fixed_address.py            (SETUP_FIXED_ADDRESS.bat runs it)

What you need first: a domain on a free Cloudflare account (buy one in Cloudflare > Domain Registration, or move
an existing domain's nameservers to Cloudflare), and a dashboard password (SETUP_SPARKZ.bat).

Steps it runs, explaining each one:
  1. `cloudflared tunnel login`: your browser opens Cloudflare; pick the domain. Cloudflare saves a certificate in
     %USERPROFILE%\\.cloudflared on this PC (never in this folder, never printed).
  2. `cloudflared tunnel create sparkz` (skipped when it already exists).
  3. `cloudflared tunnel route dns --overwrite-dns sparkz <your address>`: the address points to this tunnel.
  4. .env gets PUBLIC_HOSTNAME=<your address> and PHONE_ACCESS=on, so START_SPARKZ.bat opens the address at every
     start (phone/phone_access.py runs the tunnel).
Then: in Vercel, set SPARKZ_SERVER_URL=https://<your address> and redeploy (docs/FIXED_ADDRESS.md).

Run it again any time: every step is safe to repeat.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phone_access as pa  # noqa: E402

ENV = pa.ROOT / ".env"


def set_env_values(path: Path, values: dict[str, str]) -> None:
    """Sets KEY=value lines in .env, keeping every other line (and its order) as it is."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    done = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in values and not line.lstrip().startswith("#"):
            lines[i] = f"{key}={values[key]}"
            done.add(key)
    lines += [f"{k}={v}" for k, v in values.items() if k not in done]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def clean_hostname(text: str) -> str | None:
    h = text.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
    return h if pa.HOST_RE.match(h) else None


def cert_path() -> Path:
    return Path(os.environ.get("TUNNEL_ORIGIN_CERT") or Path.home() / ".cloudflared" / "cert.pem")


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", **kw)


def tunnel_id(exe: str, name: str) -> str | None:
    """The id of the tunnel called `name` on your Cloudflare account, or None."""
    r = run([exe, "tunnel", "list", "--output", "json"], capture_output=True)
    if r.returncode != 0:
        raise SystemExit("cloudflared could not list your tunnels:\n" + (r.stderr or r.stdout)[-800:])
    try:
        for t in json.loads(r.stdout or "[]"):
            if t.get("name") == name and not t.get("deleted_at"):
                return t.get("id")
    except json.JSONDecodeError:
        pass
    return None


def credentials_file(tid: str) -> Path:
    return cert_path().parent / f"{tid}.json"


def main() -> None:
    pa.load_env(ENV)
    why = pa.check_password()
    if why:
        raise SystemExit(why + "\nRun SETUP_SPARKZ.bat first.")
    print(__doc__.split("Steps it runs")[0])
    current = os.environ.get("PUBLIC_HOSTNAME", "").strip()
    answer = input(f"Your SPARKZ address (a name on your Cloudflare domain, e.g. sparkz.yourdomain.com)"
                   f"{' [' + current + ']' if current else ''}: ").strip() or current
    hostname = clean_hostname(answer)
    if not hostname:
        raise SystemExit(f"{answer!r} is not an address such as sparkz.yourdomain.com.")
    exe = pa.find_cloudflared()
    name = os.environ.get("TUNNEL_NAME", pa.TUNNEL_NAME).strip() or pa.TUNNEL_NAME

    if cert_path().exists():
        print(f"1. Cloudflare login: already done ({cert_path().parent}).")
    else:
        print("1. Cloudflare login: your browser opens. Log in, pick your domain and click Authorize, then come back.")
        if run([exe, "tunnel", "login"]).returncode != 0 or not cert_path().exists():
            raise SystemExit("The Cloudflare login did not finish. Run SETUP_FIXED_ADDRESS.bat again.")

    tid = tunnel_id(exe, name)
    if tid:
        print(f"2. Tunnel '{name}': already exists.")
        if not credentials_file(tid).exists():         # made on another PC: fetch this machine's copy of its key
            print("   Its key file is not on this machine: fetching it from Cloudflare ...")
            r = run([exe, "tunnel", "token", "--cred-file", str(credentials_file(tid)), name], capture_output=True)
            if r.returncode != 0 or not credentials_file(tid).exists():
                raise SystemExit("Could not fetch the tunnel's key file:\n" + (r.stderr or r.stdout)[-800:]
                                 + "\nUpdate cloudflared (winget upgrade Cloudflare.cloudflared) and run this again.")
    else:
        print(f"2. Creating the tunnel '{name}' ...")
        r = run([exe, "tunnel", "create", name], capture_output=True)
        if r.returncode != 0:
            raise SystemExit("Could not create the tunnel:\n" + (r.stderr or r.stdout)[-800:])

    print(f"3. Pointing https://{hostname} to the tunnel ...")
    r = run([exe, "tunnel", "route", "dns", "--overwrite-dns", name, hostname], capture_output=True)
    if r.returncode != 0:
        raise SystemExit(f"Cloudflare refused the address {hostname}:\n" + (r.stderr or r.stdout)[-800:]
                         + "\nThe address must end with a domain on the Cloudflare account you logged in with.")

    set_env_values(ENV, {"PUBLIC_HOSTNAME": hostname, "PHONE_ACCESS": "on"})
    print(f"4. Saved in .env: PUBLIC_HOSTNAME={hostname} and PHONE_ACCESS=on.\n")
    print("Done. Next:\n"
          "  a. Start SPARKZ again (STOP_SPARKZ.bat, then START_SPARKZ.bat). The window 'SPARKZ 3 - phone access'\n"
          f"     says when https://{hostname} is online.\n"
          "  b. Vercel: open your project > Settings > Environment Variables, add\n"
          f"        SPARKZ_SERVER_URL = https://{hostname}\n"
          "     then Deployments > the latest one > Redeploy. sparkz-trader.vercel.app then opens your SPARKZ.\n"
          "  c. Keep this PC (or your VPS) on: SPARKZ is reachable only while it runs.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
