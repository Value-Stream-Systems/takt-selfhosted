"""SQLite persistence for shop-floor capture.

Capture-first: every scan/tap writes locally and immediately, so the kiosk
keeps working even when NAV or the network is down. These sf_* tables are the
source for the (future) NAV posting queue.
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sf_employee (
    badge_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    role TEXT NOT NULL DEFAULT 'operator'
);
CREATE TABLE IF NOT EXISTS sf_clock_event (
    id TEXT PRIMARY KEY,
    badge_id TEXT NOT NULL,
    action TEXT NOT NULL,
    ts TEXT NOT NULL,
    voided INTEGER NOT NULL DEFAULT 0,
    voided_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sf_job (
    id TEXT PRIMARY KEY,
    badge_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    work_center_id TEXT NOT NULL,
    started_ts TEXT NOT NULL,
    ended_ts TEXT,
    qty_good REAL NOT NULL DEFAULT 0,
    qty_scrap REAL NOT NULL DEFAULT 0,
    scrap_reason TEXT NOT NULL DEFAULT '',
    complete INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    voided INTEGER NOT NULL DEFAULT 0,
    voided_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sf_downtime (
    id TEXT PRIMARY KEY,
    work_center_id TEXT NOT NULL,
    badge_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    ts TEXT NOT NULL,
    minutes REAL NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    voided INTEGER NOT NULL DEFAULT 0,
    voided_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sf_job_op ON sf_job(operation_id);
CREATE INDEX IF NOT EXISTS idx_sf_job_badge ON sf_job(badge_id, ended_ts);
CREATE INDEX IF NOT EXISTS idx_sf_clock_badge ON sf_clock_event(badge_id, ts);
"""

# additive upgrades for databases created before these columns existed
_MIGRATIONS = [
    "ALTER TABLE sf_employee ADD COLUMN role TEXT NOT NULL DEFAULT 'operator'",
    "ALTER TABLE sf_clock_event ADD COLUMN voided INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE sf_clock_event ADD COLUMN voided_by TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE sf_job ADD COLUMN voided INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE sf_job ADD COLUMN voided_by TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE sf_downtime ADD COLUMN voided INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE sf_downtime ADD COLUMN voided_by TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE sf_job ADD COLUMN posted INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE sf_job ADD COLUMN posted_ts TEXT NOT NULL DEFAULT ''",
]

_ISO = "%Y-%m-%dT%H:%M:%S"


def _now() -> str:
    return datetime.now().strftime(_ISO)


def default_db_path() -> Path:
    # App Service /home persists across deploys; locally falls back to cwd.
    override = os.environ.get("TAKT_FLOOR_DB")
    if override:
        return Path(override)
    return Path(os.environ.get("HOME") or Path.cwd()) / "takt_floor.db"


class FloorStore:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_db_path()
        with self._conn() as cx:
            cx.executescript(_SCHEMA)
            for mig in _MIGRATIONS:
                try:
                    cx.execute(mig)
                except sqlite3.OperationalError:
                    pass  # column already exists

    def _conn(self) -> sqlite3.Connection:
        # /data is an Azure Files (SMB) mount in cloud deploys: locks can linger
        # briefly (e.g. during revision rollover), so wait instead of failing.
        cx = sqlite3.connect(self.db_path, timeout=30)
        cx.execute("PRAGMA busy_timeout=30000")
        cx.row_factory = sqlite3.Row
        return cx

    # -- employees -----------------------------------------------------------
    def upsert_employee(
        self, badge_id: str, name: str, active: bool = True, role: str = "operator"
    ) -> dict:
        with self._conn() as cx:
            cx.execute(
                "INSERT INTO sf_employee (badge_id, name, active, role) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(badge_id) DO UPDATE SET name=excluded.name, active=excluded.active, role=excluded.role",
                (badge_id, name, int(active), role),
            )
        return {"badge_id": badge_id, "name": name, "active": active, "role": role}

    def list_employees(self) -> list[dict]:
        with self._conn() as cx:
            rows = cx.execute(
                "SELECT badge_id, name, active, role FROM sf_employee WHERE active=1 ORDER BY name"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_employee(self, badge_id: str) -> Optional[dict]:
        with self._conn() as cx:
            r = cx.execute(
                "SELECT badge_id, name, active, role FROM sf_employee WHERE badge_id=?", (badge_id,)
            ).fetchone()
        return dict(r) if r else None

    def deactivate_employee(self, badge_id: str) -> bool:
        with self._conn() as cx:
            cur = cx.execute("UPDATE sf_employee SET active=0 WHERE badge_id=?", (badge_id,))
        return cur.rowcount > 0

    # -- clock ---------------------------------------------------------------
    def clock(self, badge_id: str, action: str) -> dict:
        ts = _now()
        with self._conn() as cx:
            cx.execute(
                "INSERT INTO sf_clock_event (id, badge_id, action, ts) VALUES (?, ?, ?, ?)",
                (uuid.uuid4().hex, badge_id, action, ts),
            )
        return {"badge_id": badge_id, "action": action, "ts": ts}

    def clock_status(self, badge_id: str) -> dict:
        with self._conn() as cx:
            r = cx.execute(
                "SELECT action, ts FROM sf_clock_event WHERE badge_id=? AND voided=0 "
                "ORDER BY ts DESC, rowid DESC LIMIT 1",
                (badge_id,),
            ).fetchone()
        if r is None:
            return {"badge_id": badge_id, "clocked_in": False, "since": None}
        return {"badge_id": badge_id, "clocked_in": r["action"] == "in", "since": r["ts"]}

    def punches_for_day(self, day: str) -> list[dict]:
        with self._conn() as cx:
            rows = cx.execute(
                "SELECT c.id, c.badge_id, c.action, c.ts, COALESCE(e.name,'') AS name "
                "FROM sf_clock_event c LEFT JOIN sf_employee e ON e.badge_id=c.badge_id "
                "WHERE c.ts LIKE ? AND c.voided=0 ORDER BY c.ts",
                (f"{day}%",),
            ).fetchall()
        return [dict(r) for r in rows]

    def void_clock_event(self, event_id: str, voided_by: str) -> bool:
        with self._conn() as cx:
            cur = cx.execute(
                "UPDATE sf_clock_event SET voided=1, voided_by=? WHERE id=? AND voided=0",
                (voided_by, event_id),
            )
        return cur.rowcount > 0

    # -- jobs ----------------------------------------------------------------
    def start_job(
        self, badge_id: str, order_id: str, operation_id: str, work_center_id: str
    ) -> dict:
        job_id = uuid.uuid4().hex
        with self._conn() as cx:
            cx.execute(
                "INSERT INTO sf_job (id, badge_id, order_id, operation_id, work_center_id, started_ts) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (job_id, badge_id, order_id, operation_id, work_center_id, _now()),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def stop_job(
        self,
        job_id: str,
        qty_good: float = 0.0,
        qty_scrap: float = 0.0,
        scrap_reason: str = "",
        complete: bool = False,
        note: str = "",
    ) -> Optional[dict]:
        with self._conn() as cx:
            cur = cx.execute(
                "UPDATE sf_job SET ended_ts=?, qty_good=?, qty_scrap=?, scrap_reason=?, complete=?, note=? "
                "WHERE id=? AND ended_ts IS NULL",
                (_now(), qty_good, qty_scrap, scrap_reason, int(complete), note, job_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> Optional[dict]:
        with self._conn() as cx:
            r = cx.execute("SELECT * FROM sf_job WHERE id=?", (job_id,)).fetchone()
        return self._job_row(r) if r else None

    def void_job(self, job_id: str, voided_by: str) -> bool:
        with self._conn() as cx:
            cur = cx.execute(
                "UPDATE sf_job SET voided=1, voided_by=? WHERE id=? AND voided=0",
                (voided_by, job_id),
            )
        return cur.rowcount > 0

    def active_jobs(self, work_center_id: str = "") -> list[dict]:
        q = "SELECT * FROM sf_job WHERE ended_ts IS NULL AND voided=0"
        args: tuple = ()
        if work_center_id:
            q += " AND work_center_id=?"
            args = (work_center_id,)
        with self._conn() as cx:
            rows = cx.execute(q + " ORDER BY started_ts", args).fetchall()
        return [self._job_row(r) for r in rows]

    def active_job_for(self, badge_id: str) -> Optional[dict]:
        with self._conn() as cx:
            r = cx.execute(
                "SELECT * FROM sf_job WHERE badge_id=? AND ended_ts IS NULL AND voided=0 "
                "ORDER BY started_ts LIMIT 1",
                (badge_id,),
            ).fetchone()
        return self._job_row(r) if r else None

    def jobs_for_operations(self, operation_ids: list[str]) -> list[dict]:
        if not operation_ids:
            return []
        marks = ",".join("?" for _ in operation_ids)
        with self._conn() as cx:
            rows = cx.execute(
                f"SELECT * FROM sf_job WHERE operation_id IN ({marks}) AND voided=0 ORDER BY started_ts",
                tuple(operation_ids),
            ).fetchall()
        return [self._job_row(r) for r in rows]

    def all_jobs(self) -> list[dict]:
        with self._conn() as cx:
            rows = cx.execute("SELECT * FROM sf_job WHERE voided=0 ORDER BY started_ts").fetchall()
        return [self._job_row(r) for r in rows]

    def postable_jobs(self) -> list[dict]:
        """Ended, unvoided jobs with quantities that have not been posted to BC."""
        with self._conn() as cx:
            rows = cx.execute(
                "SELECT * FROM sf_job WHERE voided=0 AND posted=0 AND ended_ts IS NOT NULL "
                "AND (qty_good > 0 OR qty_scrap > 0) ORDER BY started_ts"
            ).fetchall()
        return [self._job_row(r) for r in rows]

    def mark_posted(self, job_ids: list[str]) -> int:
        if not job_ids:
            return 0
        marks = ",".join("?" for _ in job_ids)
        with self._conn() as cx:
            cur = cx.execute(
                f"UPDATE sf_job SET posted=1, posted_ts=? WHERE id IN ({marks}) AND posted=0",
                (_now(), *job_ids),
            )
        return cur.rowcount

    def jobs_for_day(self, day: str) -> list[dict]:
        """All jobs that started OR ended on `day` (YYYY-MM-DD), plus still-open ones."""
        like = f"{day}%"
        with self._conn() as cx:
            rows = cx.execute(
                "SELECT * FROM sf_job WHERE voided=0 AND (started_ts LIKE ? OR ended_ts LIKE ? OR ended_ts IS NULL) "
                "ORDER BY started_ts",
                (like, like),
            ).fetchall()
        return [self._job_row(r) for r in rows]

    def jobs_between(self, from_day: str, to_day: str) -> list[dict]:
        """Jobs started in [from_day, to_day] inclusive (YYYY-MM-DD)."""
        with self._conn() as cx:
            rows = cx.execute(
                "SELECT * FROM sf_job WHERE voided=0 AND started_ts >= ? AND started_ts < ? "
                "ORDER BY started_ts",
                (from_day, to_day + "T99"),
            ).fetchall()
        return [self._job_row(r) for r in rows]

    @staticmethod
    def _job_row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["complete"] = bool(d["complete"])
        if d["started_ts"] and d["ended_ts"]:
            t0 = datetime.strptime(d["started_ts"], _ISO)
            t1 = datetime.strptime(d["ended_ts"], _ISO)
            d["minutes"] = round((t1 - t0).total_seconds() / 60.0, 1)
        else:
            d["minutes"] = None
        return d

    # -- downtime ------------------------------------------------------------
    def add_downtime(
        self, work_center_id: str, reason: str, minutes: float, badge_id: str = "", note: str = ""
    ) -> dict:
        row_id = uuid.uuid4().hex
        ts = _now()
        with self._conn() as cx:
            cx.execute(
                "INSERT INTO sf_downtime (id, work_center_id, badge_id, reason, ts, minutes, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (row_id, work_center_id, badge_id, reason, ts, minutes, note),
            )
        return {
            "id": row_id,
            "work_center_id": work_center_id,
            "badge_id": badge_id,
            "reason": reason,
            "ts": ts,
            "minutes": minutes,
            "note": note,
        }

    def downtime_for_day(self, day: str) -> list[dict]:
        with self._conn() as cx:
            rows = cx.execute(
                "SELECT * FROM sf_downtime WHERE ts LIKE ? AND voided=0 ORDER BY ts", (f"{day}%",)
            ).fetchall()
        return [dict(r) for r in rows]

    def downtime_between(self, from_day: str, to_day: str) -> list[dict]:
        with self._conn() as cx:
            rows = cx.execute(
                "SELECT * FROM sf_downtime WHERE voided=0 AND ts >= ? AND ts < ? ORDER BY ts",
                (from_day, to_day + "T99"),
            ).fetchall()
        return [dict(r) for r in rows]

    def void_downtime(self, row_id: str, voided_by: str) -> bool:
        with self._conn() as cx:
            cur = cx.execute(
                "UPDATE sf_downtime SET voided=1, voided_by=? WHERE id=? AND voided=0",
                (voided_by, row_id),
            )
        return cur.rowcount > 0
