"""Accounts, sessions, guests and usage limits (SQLite, standard library only).

Who is making a request ("owner"):
  u:<id>   a signed-in account
  g:<id>   a guest (random id in a cookie) - can try the app with tighter limits
The first account created becomes the admin (settings, API keys, unlimited use, local file paths).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

DAY = 86400
SESSION_DAYS = 30

# Limits per rolling 24 h. "max_minutes" = longest source video. Overridable in config.json -> "limits".
DEFAULT_LIMITS = {
    "guest": {"projects": 1, "renders": 3, "max_minutes": 20, "max_upload_mb": 1024, "keep_hours": 24},
    "user": {"projects": 10, "renders": 60, "max_minutes": 180, "max_upload_mb": 4096, "keep_hours": 24 * 30},
    "admin": {"projects": 10 ** 6, "renders": 10 ** 6, "max_minutes": 10 ** 6, "max_upload_mb": 10 ** 6,
              "keep_hours": 10 ** 6},
}

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")


class AuthError(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.code = code


class Auth:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.path = str(db_path)
        self.lock = threading.Lock()
        self._attempts: dict[str, list[float]] = {}
        with self._db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
                pw TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(
                token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS usage(
                owner TEXT NOT NULL, ip TEXT, kind TEXT NOT NULL, ts REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS usage_owner ON usage(owner, kind, ts);
            CREATE INDEX IF NOT EXISTS usage_ip ON usage(ip, kind, ts);
            """)

    def _db(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    # ---------- passwords ----------
    @staticmethod
    def _hash(pw: str, salt: bytes | None = None) -> str:
        salt = salt or secrets.token_bytes(16)
        h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
        return f"scrypt${salt.hex()}${h.hex()}"

    @staticmethod
    def _check(pw: str, stored: str) -> bool:
        try:
            _, salt, h = stored.split("$")
            return hmac.compare_digest(Auth._hash(pw, bytes.fromhex(salt)).split("$")[2], h)
        except Exception:
            return False

    def _throttle(self, key: str):
        now = time.time()
        a = [t for t in self._attempts.get(key, []) if now - t < 600]
        if len(a) >= 10:
            raise AuthError("Too many attempts. Wait a few minutes and try again.", 429)
        a.append(now)
        self._attempts[key] = a

    # ---------- accounts ----------
    def signup(self, email: str, password: str, name: str, ip: str = "") -> dict:
        email = (email or "").strip().lower()
        name = (name or "").strip()[:60] or email.split("@")[0]
        if not EMAIL_RE.match(email):
            raise AuthError("Enter a valid email address.")
        if len(password or "") < 8:
            raise AuthError("Use at least 8 characters for the password.")
        self._throttle("signup:" + ip)
        with self.lock, self._db() as c:
            first = c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            try:
                cur = c.execute("INSERT INTO users(email,name,pw,role,created) VALUES(?,?,?,?,?)",
                                (email, name, self._hash(password), "admin" if first else "user", time.time()))
            except sqlite3.IntegrityError:
                raise AuthError("There's already an account with that email. Sign in instead.")
            return self.user(cur.lastrowid, c)

    def login(self, email: str, password: str, ip: str = "") -> dict:
        email = (email or "").strip().lower()
        self._throttle("login:" + ip)
        self._throttle("login:" + email)
        with self._db() as c:
            r = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not r or not self._check(password or "", r["pw"]):
            raise AuthError("Wrong email or password.", 401)
        return self.user(r["id"])

    def user(self, uid: int, c=None) -> dict | None:
        own = c is None
        c = c or self._db()
        try:
            r = c.execute("SELECT id,email,name,role,created FROM users WHERE id=?", (uid,)).fetchone()
            return dict(r) if r else None
        finally:
            if own:
                c.close()

    def change_password(self, uid: int, old: str, new: str):
        with self._db() as c:
            r = c.execute("SELECT pw FROM users WHERE id=?", (uid,)).fetchone()
            if not r or not self._check(old or "", r["pw"]):
                raise AuthError("Your current password is wrong.", 401)
            if len(new or "") < 8:
                raise AuthError("Use at least 8 characters for the password.")
            c.execute("UPDATE users SET pw=? WHERE id=?", (self._hash(new), uid))
            c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))

    # ---------- sessions (only a hash of the token is stored) ----------
    @staticmethod
    def _th(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def new_session(self, uid: int) -> str:
        tok = secrets.token_urlsafe(32)
        with self._db() as c:
            c.execute("INSERT INTO sessions VALUES(?,?,?)", (self._th(tok), uid, time.time() + SESSION_DAYS * DAY))
            c.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        return tok

    def session_user(self, token: str | None) -> dict | None:
        if not token or len(token) > 100:
            return None
        with self._db() as c:
            r = c.execute("SELECT user_id FROM sessions WHERE token=? AND expires>?",
                          (self._th(token), time.time())).fetchone()
            return self.user(r["user_id"], c) if r else None

    def end_session(self, token: str | None):
        if token:
            with self._db() as c:
                c.execute("DELETE FROM sessions WHERE token=?", (self._th(token),))

    # ---------- usage ----------
    def record(self, owner: str, ip: str, kind: str):
        with self._db() as c:
            c.execute("INSERT INTO usage VALUES(?,?,?,?)", (owner, ip, kind, time.time()))
            c.execute("DELETE FROM usage WHERE ts<?", (time.time() - 2 * DAY,))

    def used(self, owner: str, kind: str, ip: str | None = None) -> int:
        since = time.time() - DAY
        with self._db() as c:
            n = c.execute("SELECT COUNT(*) FROM usage WHERE owner=? AND kind=? AND ts>?", (owner, kind, since)).fetchone()[0]
            if ip:  # guests: also count by network address, so clearing cookies doesn't reset the limit
                n = max(n, c.execute("SELECT COUNT(*) FROM usage WHERE ip=? AND kind=? AND ts>? AND owner LIKE 'g:%'",
                                     (ip, kind, since)).fetchone()[0])
            return n


def new_guest_id() -> str:
    return secrets.token_urlsafe(18)


def valid_guest_id(g: str | None) -> bool:
    return bool(g) and bool(re.fullmatch(r"[A-Za-z0-9_\-]{20,40}", g))


def limits_for(role: str, cfg_limits: dict | None) -> dict:
    base = dict(DEFAULT_LIMITS.get(role, DEFAULT_LIMITS["guest"]))
    base.update((cfg_limits or {}).get(role) or {})
    return base
