"""SQLite persistence for paired devices, pairing codes, worker sessions and PINs.

Only hashes are stored: a copy of this file does not reveal a device token,
a session token, a pairing code or a PIN.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from . import core

_SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS auth_device (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT '',
    token_hash TEXT NOT NULL UNIQUE,
    created_ts TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    last_seen_ts TEXT NOT NULL DEFAULT '',
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS auth_pairing (
    code_hash TEXT PRIMARY KEY,
    expires_ts TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS auth_worker_session (
    token_hash TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    badge TEXT NOT NULL,
    expires_ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_pin (
    badge TEXT PRIMARY KEY,
    salt TEXT NOT NULL,
    hash TEXT NOT NULL,
    failed INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT NOT NULL DEFAULT ''
);
"""

ISO = "%Y-%m-%dT%H:%M:%S"
PAIRING_MINUTES = 10
PIN_ATTEMPTS = 5
PIN_LOCK_MINUTES = 5


def _ts(when: Optional[datetime] = None) -> str:
    return (when or datetime.now()).strftime(ISO)


def default_db_path() -> Path:
    override = os.environ.get("TAKT_AUTH_DB")
    if override:
        return Path(override)
    return Path(os.environ.get("HOME") or Path.cwd()) / "takt_auth.db"


class AuthStore:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_db_path()
        with self._conn() as cx:
            cx.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        cx = sqlite3.connect(self.db_path, timeout=30)
        cx.execute("PRAGMA busy_timeout=30000")
        cx.row_factory = sqlite3.Row
        return cx

    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._conn() as cx:
            return [dict(r) for r in cx.execute(sql, args).fetchall()]

    def _exec(self, sql: str, args: tuple = ()) -> int:
        with self._conn() as cx:
            return cx.execute(sql, args).rowcount

    # ---- cookie signing secret ----------------------------------------------
    def session_secret(self) -> bytes:
        """TAKT_SESSION_SECRET, else a random secret created once and kept with the data."""
        env = os.environ.get("TAKT_SESSION_SECRET", "")
        if env:
            return env.encode()
        self._exec("INSERT OR IGNORE INTO auth_kv (key, value) VALUES ('session_secret', ?)",
                   (secrets.token_hex(32),))
        return bytes.fromhex(self._rows("SELECT value FROM auth_kv WHERE key='session_secret'")[0]["value"])

    # ---- pairing ---------------------------------------------------------------
    def create_pairing(self, by: str = "") -> tuple[str, str]:
        """A one-time code and when it expires."""
        self._exec("DELETE FROM auth_pairing WHERE expires_ts < ? OR used=1", (_ts(),))
        code = core.new_pairing_code()
        expires = _ts(datetime.now() + timedelta(minutes=PAIRING_MINUTES))
        self._exec("INSERT INTO auth_pairing (code_hash, expires_ts, created_by) VALUES (?, ?, ?)",
                   (core.token_hash(code), expires, by))
        return code, expires

    def redeem_pairing(self, code: str, name: str, platform: str = "") -> Optional[dict]:
        """Use a pairing code once: returns the new device with its token, or None."""
        code_hash = core.token_hash(core.normalise_code(code))
        with self._conn() as cx:
            used = cx.execute(
                "UPDATE auth_pairing SET used=1 WHERE code_hash=? AND used=0 AND expires_ts >= ?",
                (code_hash, _ts()),
            ).rowcount
            if not used:
                return None
            by = cx.execute("SELECT created_by FROM auth_pairing WHERE code_hash=?", (code_hash,)).fetchone()[0]
            token = core.new_token()
            device = {"id": uuid.uuid4().hex[:12], "name": name.strip()[:60] or "Scanner",
                      "platform": platform.strip()[:60], "created_ts": _ts(), "created_by": by}
            cx.execute(
                "INSERT INTO auth_device (id, name, platform, token_hash, created_ts, created_by) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (device["id"], device["name"], device["platform"], core.token_hash(token),
                 device["created_ts"], by),
            )
        return {**device, "token": token}

    # ---- devices ---------------------------------------------------------------
    def device_by_token(self, token: str) -> Optional[dict]:
        rows = self._rows("SELECT id, name, last_seen_ts FROM auth_device WHERE token_hash=? AND revoked=0",
                          (core.token_hash(token),))
        if not rows:
            return None
        device = rows[0]
        now = _ts()
        if device["last_seen_ts"][:16] != now[:16]:  # at most one write a minute
            self._exec("UPDATE auth_device SET last_seen_ts=? WHERE id=?", (now, device["id"]))
        return device

    def devices(self) -> list[dict]:
        return self._rows(
            "SELECT d.id, d.name, d.platform, d.created_ts, d.created_by, d.last_seen_ts, "
            "(SELECT s.badge FROM auth_worker_session s WHERE s.device_id=d.id AND s.expires_ts >= ? "
            " ORDER BY s.expires_ts DESC LIMIT 1) AS badge "
            "FROM auth_device d WHERE d.revoked=0 ORDER BY d.name, d.created_ts", (_ts(),))

    def revoke_device(self, device_id: str) -> bool:
        self._exec("DELETE FROM auth_worker_session WHERE device_id=?", (device_id,))
        return self._exec("UPDATE auth_device SET revoked=1 WHERE id=? AND revoked=0", (device_id,)) > 0

    # ---- PINs --------------------------------------------------------------------
    def set_pin(self, badge: str, pin: str) -> None:
        salt, digest = core.hash_pin(pin)
        self._exec(
            "INSERT INTO auth_pin (badge, salt, hash, failed, locked_until) VALUES (?, ?, ?, 0, '') "
            "ON CONFLICT(badge) DO UPDATE SET salt=excluded.salt, hash=excluded.hash, failed=0, locked_until=''",
            (badge, salt, digest),
        )
        self._exec("DELETE FROM auth_worker_session WHERE badge=?", (badge,))  # a reset signs the worker out

    def pin_states(self) -> dict[str, dict]:
        now = _ts()
        return {r["badge"]: {"has_pin": True, "locked": r["locked_until"] > now}
                for r in self._rows("SELECT badge, locked_until FROM auth_pin")}

    def verify_pin(self, badge: str, pin: str) -> str:
        """'ok' | 'no_pin' | 'locked' | 'wrong'. Five wrong tries lock the badge for five minutes."""
        rows = self._rows("SELECT * FROM auth_pin WHERE badge=?", (badge,))
        if not rows:
            return "no_pin"
        row = rows[0]
        if row["locked_until"] > _ts():
            return "locked"
        if core.check_pin(pin, row["salt"], row["hash"]):
            self._exec("UPDATE auth_pin SET failed=0, locked_until='' WHERE badge=?", (badge,))
            return "ok"
        failed = row["failed"] + 1
        if failed >= PIN_ATTEMPTS:
            until = _ts(datetime.now() + timedelta(minutes=PIN_LOCK_MINUTES))
            self._exec("UPDATE auth_pin SET failed=0, locked_until=? WHERE badge=?", (until, badge))
            return "locked"
        self._exec("UPDATE auth_pin SET failed=? WHERE badge=?", (failed, badge))
        return "wrong"

    # ---- worker sessions -----------------------------------------------------------
    def open_session(self, device_id: str, badge: str) -> str:
        self._exec("DELETE FROM auth_worker_session WHERE device_id=? OR expires_ts < ?", (device_id, _ts()))
        token = core.new_token()
        self._exec(
            "INSERT INTO auth_worker_session (token_hash, device_id, badge, expires_ts) VALUES (?, ?, ?, ?)",
            (core.token_hash(token), device_id, badge,
             _ts(datetime.now() + timedelta(seconds=core.SESSION_SECONDS))),
        )
        return token

    def session_badge(self, device_id: str, token: str) -> str:
        rows = self._rows(
            "SELECT badge FROM auth_worker_session WHERE token_hash=? AND device_id=? AND expires_ts >= ?",
            (core.token_hash(token), device_id, _ts()),
        )
        return rows[0]["badge"] if rows else ""

    def close_sessions(self, device_id: str) -> None:
        self._exec("DELETE FROM auth_worker_session WHERE device_id=?", (device_id,))
