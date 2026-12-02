"""
Login for the dashboard and the phone app, when SPARKZ_DASHBOARD_PASSWORD (or its hash) is set.

  password   kept as a PBKDF2-SHA256 hash (SPARKZ_DASHBOARD_PASSWORD_HASH, written by SETUP_SPARKZ.bat); a plain
             SPARKZ_DASHBOARD_PASSWORD from an older .env is hashed in memory at start. Compared in constant time.
  sessions   POST /api/auth/login returns a signed token (HMAC-SHA256 over its expiry and id) valid
             SPARKZ_SESSION_DAYS (7); every /api call and the WebSockets carry it (Authorization: Bearer ...).
             The signing key lives in data/auth_secret (created once); "sign out everywhere" replaces it, which ends
             every session at once.
  lockout    5 wrong passwords from one address in 15 minutes lock that address for 15 minutes; 20 wrong passwords
             from anywhere in an hour lock every login for an hour. Each lock (and the first failure of a burst)
             is sent to Telegram. Behind the phone tunnel the address is Cloudflare's CF-Connecting-IP.
  rate limit 600 API requests a minute per address (the app needs about 40).

The old X-Dashboard-Key header (the password itself) is still accepted, with the same lockout, so an old browser
tab keeps working until it is reloaded.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

ITER = 200_000
PER_IP, PER_IP_WINDOW, PER_IP_LOCK = 5, 15 * 60, 15 * 60
GLOBAL, GLOBAL_WINDOW, GLOBAL_LOCK = 20, 3600, 3600
RATE, RATE_WINDOW = 600, 60


def hash_password(pw: str, salt: bytes | None = None, iterations: int = ITER) -> str:
    salt = salt or secrets.token_bytes(16)
    d = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(d).decode()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, it, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        d = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(it))
        return hmac.compare_digest(d, base64.b64decode(digest))
    except Exception:
        return False


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Auth:
    def __init__(self, env=os.environ, data_dir: Path | None = None, clock=time.time, notify=None):
        from app.config import DATA_DIR
        self.clock, self.notify = clock, notify
        self.data_dir = data_dir or DATA_DIR
        self.lock = threading.Lock()
        h = env.get("SPARKZ_DASHBOARD_PASSWORD_HASH", "").strip()
        pw = env.get("SPARKZ_DASHBOARD_PASSWORD", "")
        self.stored = h or (hash_password(pw) if pw else "")
        self.days = float(env.get("SPARKZ_SESSION_DAYS", "7") or 7)
        self.fails: dict[str, deque] = defaultdict(deque)
        self.all_fails: deque = deque()
        self.locked: dict[str, float] = {}
        self.global_lock = 0.0
        self.hits: dict[str, deque] = defaultdict(deque)
        self.legacy_ok: dict[str, float] = {}
        self._secret = None

    @property
    def enabled(self) -> bool:
        return bool(self.stored)

    # ------------------------------------------------------------------ signing key
    def secret(self) -> bytes:
        if self._secret is None:
            f = self.data_dir / "auth_secret"
            try:
                self._secret = bytes.fromhex(f.read_text().strip())
            except Exception:
                self._secret = secrets.token_bytes(32)
                try:
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_text(self._secret.hex())
                except OSError:
                    pass
        return self._secret

    def sign_out_everywhere(self) -> None:
        self._secret = secrets.token_bytes(32)
        try:
            (self.data_dir / "auth_secret").write_text(self._secret.hex())
        except OSError:
            pass

    def token(self) -> str:
        body = _b64(json.dumps({"exp": int(self.clock() + self.days * 86400), "sid": secrets.token_hex(8)}).encode())
        sig = _b64(hmac.new(self.secret(), body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def token_ok(self, tok: str | None) -> bool:
        if not tok or "." not in tok:
            return False
        body, sig = tok.rsplit(".", 1)
        good = _b64(hmac.new(self.secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return False
        try:
            return json.loads(_unb64(body))["exp"] > self.clock()
        except Exception:
            return False

    # ------------------------------------------------------------------ password checks with lockout
    def blocked(self, ip: str) -> str | None:
        now = self.clock()
        if self.global_lock > now:
            return f"too many wrong passwords: logins are locked for {int(self.global_lock - now) // 60 + 1} min"
        if self.locked.get(ip, 0) > now:
            return f"too many wrong passwords from this device: locked for {int(self.locked[ip] - now) // 60 + 1} min"
        return None

    def check_password(self, pw: str, ip: str) -> tuple[bool, str | None]:
        with self.lock:
            why = self.blocked(ip)
            if why:
                return False, why
            if verify_password(pw or "", self.stored):
                self.fails.pop(ip, None)
                return True, None
            now = self.clock()
            q = self.fails[ip]
            q.append(now)
            while q and now - q[0] > PER_IP_WINDOW:
                q.popleft()
            self.all_fails.append(now)
            while self.all_fails and now - self.all_fails[0] > GLOBAL_WINDOW:
                self.all_fails.popleft()
            msg = None
            if len(q) >= PER_IP:
                self.locked[ip] = now + PER_IP_LOCK
                msg = f"🔒 SPARKZ login: {len(q)} wrong passwords from {ip}; that address is locked for 15 minutes."
            if len(self.all_fails) >= GLOBAL:
                self.global_lock = now + GLOBAL_LOCK
                msg = f"🔒 SPARKZ login: {len(self.all_fails)} wrong passwords in an hour; ALL logins locked for 1 hour."
            if msg is None and len(q) == 1:
                msg = f"⚠️ SPARKZ login: a wrong password was entered from {ip}."
        if msg:
            self._tell(msg)
        return False, "wrong password"

    def _tell(self, text: str) -> None:
        if self.notify is not None:
            try:
                self.notify(text)
            except Exception:
                pass

    # ------------------------------------------------------------------ requests
    def rate_ok(self, ip: str) -> bool:
        now = self.clock()
        with self.lock:
            q = self.hits[ip]
            q.append(now)
            while q and now - q[0] > RATE_WINDOW:
                q.popleft()
            return len(q) <= RATE

    def request_ok(self, bearer: str | None, legacy_key: str | None, ip: str) -> bool:
        if not self.enabled:
            return True
        if bearer and self.token_ok(bearer):
            return True
        if legacy_key:
            if looks_like_token(legacy_key):
                return self.token_ok(legacy_key)          # an expired token is not a wrong password
            k = hashlib.sha256(legacy_key.encode()).hexdigest()
            if self.legacy_ok.get(k, 0) > self.clock():
                return True
            ok = self.check_password(legacy_key, ip)[0]
            if ok:
                self.legacy_ok[k] = self.clock() + 600    # do not re-hash the password on every request
            return ok
        return False


def looks_like_token(s: str) -> bool:
    parts = s.split(".")
    return len(parts) == 2 and len(s) > 40 and all(p and all(c.isalnum() or c in "-_" for c in p) for p in parts)


def client_ip(headers, client) -> str:
    return (headers.get("cf-connecting-ip") or (client.host if client else "") or "?").strip()


AUTH: Auth | None = None
_KEY: tuple | None = None


def get_auth() -> Auth:
    """The process-wide Auth, rebuilt if the password settings change (tests, a reloaded .env)."""
    global AUTH, _KEY
    key = (os.environ.get("SPARKZ_DASHBOARD_PASSWORD", ""), os.environ.get("SPARKZ_DASHBOARD_PASSWORD_HASH", ""))
    if AUTH is None or key != _KEY:
        notify = AUTH.notify if AUTH is not None else None
        AUTH, _KEY = Auth(), key
        AUTH.notify = notify
    return AUTH
