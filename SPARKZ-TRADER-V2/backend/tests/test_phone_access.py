"""Phone access: only with a dashboard password; the tunnel address is found, saved and cleared."""

import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("phone_access", Path(__file__).resolve().parents[2] / "phone" / "phone_access.py")
pa = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pa)


def test_needs_a_real_password():
    assert "at least 10" in pa.check_password({})
    assert pa.check_password({"SPARKZ_DASHBOARD_PASSWORD": "short"}) is not None
    assert pa.check_password({"SPARKZ_DASHBOARD_PASSWORD": "long enough pw"}) is None


def test_finds_the_address_in_cloudflared_output(tmp_path, monkeypatch):
    monkeypatch.setattr(pa, "LINK_FILE", tmp_path / "data" / "phone_link.txt")
    out = ["2026-12-01T10:00:00Z INF Thank you for trying Cloudflare Tunnel...",
           "2026-12-01T10:00:02Z INF |  https://quiet-river-cars-test.trycloudflare.com  |",
           "2026-12-01T10:00:03Z INF Registered tunnel connection"]
    got = []
    link = pa.watch(iter(out), lambda l: (got.append(l), pa.save_link(l)))
    assert link == "https://quiet-river-cars-test.trycloudflare.com" and got == [link]
    assert pa.LINK_FILE.read_text() == link
    pa.clear_link()
    assert not pa.LINK_FILE.exists()
    assert pa.watch(iter(["no address here"]), got.append) is None


def test_telegram_skipped_without_details(monkeypatch):
    called = []
    monkeypatch.setattr(pa.urllib.request, "urlopen", lambda *a, **k: called.append(1))
    pa.telegram("hello", {})
    assert called == []


def test_server_reads_the_saved_link(tmp_path, monkeypatch):
    import app.config as cfg
    from app.api import state
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)
    assert state.phone_link() is None
    (tmp_path / "phone_link.txt").write_text("https://x.trycloudflare.com\n")
    assert state.phone_link() == "https://x.trycloudflare.com"


def test_a_damaged_cloudflared_is_replaced_and_a_bad_download_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(pa, "TOOLS", tmp_path)
    monkeypatch.setattr(pa.shutil, "which", lambda name: None)
    monkeypatch.setattr(pa.os, "name", "nt")
    (tmp_path / "cloudflared.exe").write_bytes(b"<html>not a program</html>")          # cut download / error page
    good = b"MZ" + b"\0" * pa.MIN_EXE_BYTES

    def fetch(url, dest):
        dest.write_bytes(good)
    assert pa.find_cloudflared(log=lambda m: None, fetch=fetch) == str(tmp_path / "cloudflared.exe")
    assert pa.valid_exe(tmp_path / "cloudflared.exe") and not (tmp_path / "cloudflared.exe.part").exists()
    (tmp_path / "cloudflared.exe").unlink()
    import pytest
    with pytest.raises(SystemExit, match="incomplete or was blocked"):
        pa.find_cloudflared(log=lambda m: None, fetch=lambda url, dest: dest.write_bytes(b"blocked"))
    assert not (tmp_path / "cloudflared.exe.part").exists()


def test_start_problems_are_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(pa, "TOOLS", tmp_path)
    exe = tmp_path / "cloudflared.exe"
    exe.write_bytes(b"x")
    e = OSError("blocked")
    e.winerror = 225
    msg = pa.start_problem(e, str(exe))
    assert "antivirus" in msg and "winget install" in msg and not exe.exists()
    e2 = OSError("bad")
    e2.winerror = 193
    assert "damaged" in pa.start_problem(e2, "C:/elsewhere/cloudflared.exe")


def test_fixed_address_mode(tmp_path, monkeypatch):
    import pytest
    assert pa.fixed_hostname({}) is None
    assert pa.fixed_hostname({"PUBLIC_HOSTNAME": "https://Sparkz.Example.com/"}) == "sparkz.example.com"
    with pytest.raises(SystemExit):
        pa.fixed_hostname({"PUBLIC_HOSTNAME": "not a host"})
    assert pa.tunnel_command("cf", "8010", "sparkz.example.com", {}) == \
        ["cf", "tunnel", "--no-autoupdate", "run", "--url", "http://127.0.0.1:8010", "sparkz"]
    assert "run" not in pa.tunnel_command("cf", "8010", None, {})
    monkeypatch.setattr(pa, "LINK_FILE", tmp_path / "phone_link.txt")
    got = []
    out = ["INF Starting tunnel tunnelID=abc", "INF Registered tunnel connection connIndex=0 location=los01"]
    assert pa.watch_fixed(iter(out), "sparkz.example.com", got.append) == "https://sparkz.example.com"
    assert got == ["https://sparkz.example.com"]


def test_fixed_address_setup_keeps_other_env_lines(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "phone"))
    import fixed_address as fa
    env = tmp_path / ".env"
    env.write_text("# comment\nSPARKZ_PRESET=assistant_daily\nPHONE_ACCESS=off\n")
    fa.set_env_values(env, {"PUBLIC_HOSTNAME": "sparkz.example.com", "PHONE_ACCESS": "on"})
    assert env.read_text() == "# comment\nSPARKZ_PRESET=assistant_daily\nPHONE_ACCESS=on\nPUBLIC_HOSTNAME=sparkz.example.com\n"
    assert fa.clean_hostname("https://SPARKZ.example.com/app") == "sparkz.example.com"
    assert fa.clean_hostname("hello") is None


def test_fixed_address_setup_on_a_second_machine(tmp_path, monkeypatch):
    """The tunnel exists already (made on another PC): setup fetches its key file, routes the address and saves .env."""
    import subprocess
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "phone"))
    import fixed_address as fa
    cert = tmp_path / ".cloudflared" / "cert.pem"
    cert.parent.mkdir()
    cert.write_text("cert")
    env = tmp_path / ".env"
    env.write_text("SPARKZ_DASHBOARD_PASSWORD=long enough password\n")
    monkeypatch.setenv("TUNNEL_ORIGIN_CERT", str(cert))
    monkeypatch.setattr(fa, "ENV", env)
    monkeypatch.setattr(fa.pa, "load_env", lambda path: None)
    monkeypatch.setenv("SPARKZ_DASHBOARD_PASSWORD", "long enough password")
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("PUBLIC_HOSTNAME", raising=False)
    monkeypatch.setattr(fa.pa, "find_cloudflared", lambda *a, **k: "cf")
    monkeypatch.setattr("builtins.input", lambda prompt="": "https://Sparkz.Example.com/")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd[1:])
        out = ""
        if cmd[1:3] == ["tunnel", "list"]:
            out = '[{"id": "abc-123", "name": "sparkz", "deleted_at": null}]'
        if cmd[1:3] == ["tunnel", "token"]:
            Path(cmd[cmd.index("--cred-file") + 1]).write_text("{}")
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(fa, "run", fake_run)
    fa.main()
    assert ["tunnel", "create", "sparkz"] not in calls
    assert (cert.parent / "abc-123.json").exists()
    assert ["tunnel", "route", "dns", "--overwrite-dns", "sparkz", "sparkz.example.com"] in calls
    text = env.read_text()
    assert "PUBLIC_HOSTNAME=sparkz.example.com" in text and "PHONE_ACCESS=on" in text
