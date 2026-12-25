"""SQLite persistence for warehouse work: released waves, directed tasks,
exceptions and dock appointments.

Capture-first, like the floor store: every confirmation is written locally at
once, so handhelds keep working when Business Central or the network is down.
Completed tasks wait here until they are registered in Business Central.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS wh_worker (
    badge TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'operator',
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS wh_wave (
    id TEXT PRIMARY KEY,
    grp TEXT NOT NULL DEFAULT '',
    released_ts TEXT NOT NULL,
    released_by TEXT NOT NULL DEFAULT '',
    deadline TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS wh_task (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    priority INTEGER NOT NULL DEFAULT 5,
    due_ts TEXT NOT NULL DEFAULT '',
    wave_id TEXT NOT NULL DEFAULT '',
    batch_id TEXT NOT NULL DEFAULT '',
    seq INTEGER NOT NULL DEFAULT 0,
    item_no TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    from_bin TEXT NOT NULL DEFAULT '',
    to_bin TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    qty_done REAL NOT NULL DEFAULT 0,
    document_no TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0,
    tote TEXT NOT NULL DEFAULT '',
    badge TEXT NOT NULL DEFAULT '',
    created_ts TEXT NOT NULL,
    started_ts TEXT NOT NULL DEFAULT '',
    ended_ts TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    bc_no TEXT NOT NULL DEFAULT '',
    bc_line INTEGER NOT NULL DEFAULT 0,
    bc_place_line INTEGER NOT NULL DEFAULT 0,
    posted INTEGER NOT NULL DEFAULT 0,
    posted_ts TEXT NOT NULL DEFAULT '',
    interleaved INTEGER NOT NULL DEFAULT 0,
    done_seq INTEGER NOT NULL DEFAULT 0,
    uom TEXT NOT NULL DEFAULT '',
    pack_uom TEXT NOT NULL DEFAULT '',
    pack_qty REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS wh_exception (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    bin TEXT NOT NULL DEFAULT '',
    item_no TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    task_id TEXT NOT NULL DEFAULT '',
    badge TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    resolved INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS wh_receipt (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    badge TEXT NOT NULL DEFAULT '',
    document_no TEXT NOT NULL,
    line_no INTEGER NOT NULL DEFAULT 0,
    item_no TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    lot_no TEXT NOT NULL DEFAULT '',
    serial_no TEXT NOT NULL DEFAULT '',
    expiry TEXT NOT NULL DEFAULT '',
    posted INTEGER NOT NULL DEFAULT 0,
    posted_ts TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'purchase'
);
CREATE TABLE IF NOT EXISTS wh_appointment (
    id TEXT PRIMARY KEY,
    door TEXT NOT NULL,
    start_ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wh_override (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (kind, key)
);
CREATE TABLE IF NOT EXISTS wh_plate (
    no TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'pallet',
    status TEXT NOT NULL DEFAULT 'new',
    bin TEXT NOT NULL DEFAULT '',
    parent TEXT NOT NULL DEFAULT '',
    document_no TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT '',
    badge TEXT NOT NULL DEFAULT '',
    created_ts TEXT NOT NULL,
    updated_ts TEXT NOT NULL,
    dirty INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS wh_plate_line (
    plate_no TEXT NOT NULL,
    item_no TEXT NOT NULL,
    lot_no TEXT NOT NULL DEFAULT '',
    serial_no TEXT NOT NULL DEFAULT '',
    expiry TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (plate_no, item_no, lot_no, serial_no)
);
CREATE TABLE IF NOT EXISTS wh_plate_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    plate_no TEXT NOT NULL,
    kind TEXT NOT NULL,
    badge TEXT NOT NULL DEFAULT '',
    bin TEXT NOT NULL DEFAULT '',
    item_no TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS wh_counter (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_wh_plate_bin ON wh_plate(bin, status);
CREATE INDEX IF NOT EXISTS idx_wh_plate_line_item ON wh_plate_line(item_no);
CREATE INDEX IF NOT EXISTS idx_wh_plate_event_plate ON wh_plate_event(plate_no, id);
CREATE INDEX IF NOT EXISTS idx_wh_task_status ON wh_task(status, kind);
CREATE INDEX IF NOT EXISTS idx_wh_task_badge ON wh_task(badge, status);
CREATE INDEX IF NOT EXISTS idx_wh_task_batch ON wh_task(batch_id, seq);
"""

# columns newer than the first release: added to databases created before them
_TASK_COLUMNS_ADDED = {
    "uom": "TEXT NOT NULL DEFAULT ''",  # base unit of the item (EA)
    "pack_uom": "TEXT NOT NULL DEFAULT ''",  # unit the worker handles (CA), when stock is held in packs
    "pack_qty": "REAL NOT NULL DEFAULT 0",  # base units per pack
    "tracking": "TEXT NOT NULL DEFAULT ''",  # lot | serial | lot+serial: what must be scanned
    "lot_no": "TEXT NOT NULL DEFAULT ''",  # the lot Business Central put on the line, or blank
    "serial_no": "TEXT NOT NULL DEFAULT ''",
    "expiry": "TEXT NOT NULL DEFAULT ''",
    "line_uom": "TEXT NOT NULL DEFAULT ''",  # the unit the Business Central line is written in
    "breakbulk": "INTEGER NOT NULL DEFAULT 0",  # a case is opened in the bin for this line
    "parts": "TEXT NOT NULL DEFAULT ''",  # JSON: what was really done (see parts.py)
}

_RECEIPT_COLUMNS_ADDED = {
    "source_type": "TEXT NOT NULL DEFAULT 'purchase'",  # purchase | transfer | return
    "plate_no": "TEXT NOT NULL DEFAULT ''",  # the license plate this count was put on
}

ISO = "%Y-%m-%dT%H:%M:%S"
OPEN_STATES = ("open", "active")
DONE_STATES = ("done", "short")


def now_ts() -> str:
    return datetime.now().strftime(ISO)


def default_db_path() -> Path:
    override = os.environ.get("TAKT_WAREHOUSE_DB")
    if override:
        return Path(override)
    return Path(os.environ.get("HOME") or Path.cwd()) / "takt_warehouse.db"


class WarehouseStore:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_db_path()
        with self._conn() as cx:
            cx.executescript(_SCHEMA)
            have = {r["name"] for r in cx.execute("PRAGMA table_info(wh_task)")}
            for col, ddl in _TASK_COLUMNS_ADDED.items():
                if col not in have:
                    cx.execute(f"ALTER TABLE wh_task ADD COLUMN {col} {ddl}")
            have = {r["name"] for r in cx.execute("PRAGMA table_info(wh_receipt)")}
            for col, ddl in _RECEIPT_COLUMNS_ADDED.items():
                if col not in have:
                    cx.execute(f"ALTER TABLE wh_receipt ADD COLUMN {col} {ddl}")

    def _conn(self) -> sqlite3.Connection:
        cx = sqlite3.connect(self.db_path, timeout=30)
        cx.execute("PRAGMA busy_timeout=30000")
        cx.row_factory = sqlite3.Row
        return cx

    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._conn() as cx:
            return [dict(r) for r in cx.execute(sql, args).fetchall()]

    def _exec(self, sql: str, args: tuple = ()) -> None:
        with self._conn() as cx:
            cx.execute(sql, args)

    # ---- workers -----------------------------------------------------------
    def upsert_worker(self, badge: str, name: str, role: str = "operator", active: bool = True) -> dict:
        self._exec(
            "INSERT INTO wh_worker (badge, name, role, active) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(badge) DO UPDATE SET name=excluded.name, role=excluded.role, active=excluded.active",
            (badge, name, role, int(active)),
        )
        return {"badge": badge, "name": name, "role": role, "active": active}

    def workers(self) -> list[dict]:
        return self._rows("SELECT badge, name, role FROM wh_worker WHERE active=1 ORDER BY name")

    def worker_badges(self) -> set[str]:
        """Every badge ever on the roster, switched off or not."""
        return {r["badge"] for r in self._rows("SELECT badge FROM wh_worker")}

    def worker(self, badge: str) -> Optional[dict]:
        rows = self._rows("SELECT badge, name, role FROM wh_worker WHERE badge=? AND active=1", (badge,))
        return rows[0] if rows else None

    # ---- waves -------------------------------------------------------------
    def add_wave(self, wave_id: str, grp: str, deadline: str, payload: dict, by: str = "") -> None:
        self._exec(
            "INSERT OR REPLACE INTO wh_wave (id, grp, released_ts, released_by, deadline, payload) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (wave_id, grp, now_ts(), by, deadline, json.dumps(payload, default=str)),
        )

    def waves(self, since: str = "") -> list[dict]:
        rows = self._rows("SELECT * FROM wh_wave WHERE released_ts >= ? ORDER BY deadline, id", (since,))
        for r in rows:
            r["payload"] = json.loads(r["payload"] or "{}")
        return rows

    def wave_counts(self, since: str = "") -> dict[str, int]:
        return {
            r["grp"]: r["n"]
            for r in self._rows(
                "SELECT grp, COUNT(*) AS n FROM wh_wave WHERE released_ts >= ? GROUP BY grp", (since,)
            )
        }

    # ---- tasks -------------------------------------------------------------
    def add_task(self, **f) -> dict:
        row = {
            "id": uuid.uuid4().hex[:12], "kind": "pick", "status": "open", "priority": 5, "due_ts": "",
            "wave_id": "", "batch_id": "", "seq": 0, "item_no": "", "description": "", "from_bin": "",
            "to_bin": "", "qty": 0.0, "qty_done": 0.0, "document_no": "", "line_no": 0, "tote": "",
            "badge": "", "created_ts": now_ts(), "started_ts": "", "ended_ts": "", "note": "",
            "bc_no": "", "bc_line": 0, "bc_place_line": 0, "posted": 0, "posted_ts": "", "interleaved": 0,
            "done_seq": 0, "uom": "", "pack_uom": "", "pack_qty": 0.0, "tracking": "", "lot_no": "",
            "serial_no": "", "expiry": "", "line_uom": "", "breakbulk": 0, "parts": "",
        }
        row.update(f)
        cols = ", ".join(row)
        self._exec(f"INSERT INTO wh_task ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        return row

    def task(self, task_id: str) -> Optional[dict]:
        rows = self._rows("SELECT * FROM wh_task WHERE id=?", (task_id,))
        return rows[0] if rows else None

    def tasks(self, states: tuple[str, ...] = (), since: str = "", kind: str = "") -> list[dict]:
        sql, args = "SELECT * FROM wh_task WHERE created_ts >= ?", [since]
        if states:
            sql += f" AND status IN ({', '.join('?' * len(states))})"
            args += list(states)
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        return self._rows(sql + " ORDER BY priority, due_ts, batch_id, seq, created_ts", tuple(args))

    def update_task(self, task_id: str, **f) -> None:
        if not f:
            return
        sets = ", ".join(f"{k}=?" for k in f)
        self._exec(f"UPDATE wh_task SET {sets} WHERE id=?", (*f.values(), task_id))

    def next_done_seq(self) -> int:
        """Order of confirmation; timestamps alone tie within a second."""
        return int(self._rows("SELECT COALESCE(MAX(done_seq), 0) + 1 AS n FROM wh_task")[0]["n"])

    def claim_batch(self, batch_id: str, badge: str) -> None:
        self._exec(
            "UPDATE wh_task SET badge=? WHERE batch_id=? AND status='open' AND badge=''", (badge, batch_id)
        )

    def has_open(self, kind: str, from_bin: str, to_bin: str, item_no: str) -> bool:
        return bool(self._rows(
            "SELECT 1 FROM wh_task WHERE kind=? AND from_bin=? AND to_bin=? AND item_no=? "
            "AND status IN ('open','active') LIMIT 1", (kind, from_bin, to_bin, item_no),
        ))

    def has_bc_line(self, bc_no: str, bc_line: int, place_line: Optional[int] = None) -> bool:
        """Is there a task for this take line, or, when a place line is named, for that take
        going to that place?"""
        if place_line is None:
            return bool(self._rows(
                "SELECT 1 FROM wh_task WHERE bc_no=? AND bc_line=? AND status != 'cancelled' LIMIT 1",
                (bc_no, bc_line),
            ))
        return bool(self._rows(
            "SELECT 1 FROM wh_task WHERE bc_no=? AND bc_line=? AND bc_place_line=? AND status != 'cancelled' LIMIT 1",
            (bc_no, bc_line, place_line),
        ))

    def last_done(self, badge: str) -> Optional[dict]:
        rows = self._rows(
            "SELECT * FROM wh_task WHERE badge=? AND status IN ('done','short') "
            "ORDER BY ended_ts DESC LIMIT 1", (badge,),
        )
        return rows[0] if rows else None

    # ---- receiving: what was counted on the dock -----------------------------
    def add_receipt(self, **f) -> dict:
        row = {"id": uuid.uuid4().hex[:12], "ts": now_ts(), "badge": "", "document_no": "", "line_no": 0,
               "item_no": "", "qty": 0.0, "lot_no": "", "serial_no": "", "expiry": "", "posted": 0, "posted_ts": "",
               "source_type": "purchase", "plate_no": ""}
        row.update(f)
        self._exec(f"INSERT INTO wh_receipt ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                   tuple(row.values()))
        return row

    def receipts(self, posted: Optional[bool] = None, since: str = "") -> list[dict]:
        sql, args = "SELECT * FROM wh_receipt WHERE ts >= ?", [since]
        if posted is not None:
            sql += " AND posted=?"
            args.append(int(posted))
        return self._rows(sql + " ORDER BY document_no, line_no, ts", tuple(args))

    def receipt(self, receipt_id: str) -> Optional[dict]:
        rows = self._rows("SELECT * FROM wh_receipt WHERE id=?", (receipt_id,))
        return rows[0] if rows else None

    def delete_receipt(self, receipt_id: str) -> bool:
        gone = bool(self._rows("SELECT 1 FROM wh_receipt WHERE id=? AND posted=0", (receipt_id,)))
        self._exec("DELETE FROM wh_receipt WHERE id=? AND posted=0", (receipt_id,))
        return gone

    def mark_receipts(self, ids: list[str]) -> None:
        for receipt_id in ids:
            self._exec("UPDATE wh_receipt SET posted=1, posted_ts=? WHERE id=?", (now_ts(), receipt_id))

    # ---- license plates ---------------------------------------------------------
    def next_number(self, name: str) -> int:
        """The next value of a named counter (plate numbers, SSCC serial references)."""
        with self._conn() as cx:
            cx.execute("INSERT INTO wh_counter (name, value) VALUES (?, 1) "
                       "ON CONFLICT(name) DO UPDATE SET value = value + 1", (name,))
            return int(cx.execute("SELECT value FROM wh_counter WHERE name=?", (name,)).fetchone()[0])

    def add_plate(self, **f) -> dict:
        row = {"no": "", "kind": "pallet", "status": "new", "bin": "", "parent": "", "document_no": "",
               "source_type": "", "badge": "", "created_ts": now_ts(), "updated_ts": now_ts(), "dirty": 1}
        row.update(f)
        self._exec(f"INSERT INTO wh_plate ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                   tuple(row.values()))
        return row

    def plate(self, no: str) -> Optional[dict]:
        rows = self._rows("SELECT * FROM wh_plate WHERE no=?", (no,))
        return rows[0] if rows else None

    def plates(self, statuses: tuple[str, ...] = (), bin: str = "", parent: Optional[str] = None,
               dirty: Optional[bool] = None) -> list[dict]:
        sql, args = "SELECT * FROM wh_plate WHERE 1=1", []
        if statuses:
            sql += f" AND status IN ({', '.join('?' * len(statuses))})"
            args += list(statuses)
        if bin:
            sql += " AND bin=?"
            args.append(bin)
        if parent is not None:
            sql += " AND parent=?"
            args.append(parent)
        if dirty is not None:
            sql += " AND dirty=?"
            args.append(int(dirty))
        return self._rows(sql + " ORDER BY no", tuple(args))

    def update_plate(self, no: str, **f) -> None:
        f = {**f, "updated_ts": now_ts(), "dirty": f.get("dirty", 1)}
        sets = ", ".join(f"{k}=?" for k in f)
        self._exec(f"UPDATE wh_plate SET {sets} WHERE no=?", (*f.values(), no))

    def plate_lines(self, no: str = "", item_no: str = "") -> list[dict]:
        sql, args = "SELECT * FROM wh_plate_line WHERE qty > 0", []
        if no:
            sql += " AND plate_no=?"
            args.append(no)
        if item_no:
            sql += " AND item_no=?"
            args.append(item_no)
        return self._rows(sql + " ORDER BY plate_no, item_no, expiry, lot_no, serial_no", tuple(args))

    def set_plate_line(self, no: str, item_no: str, lot_no: str, serial_no: str, qty: float, expiry: str = "") -> None:
        """Set what a plate holds of one item, lot and serial number; nothing left removes the line."""
        with self._conn() as cx:
            if qty <= 1e-9:
                cx.execute("DELETE FROM wh_plate_line WHERE plate_no=? AND item_no=? AND lot_no=? AND serial_no=?",
                           (no, item_no, lot_no, serial_no))
            else:
                cx.execute(
                    "INSERT INTO wh_plate_line (plate_no, item_no, lot_no, serial_no, expiry, qty) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(plate_no, item_no, lot_no, serial_no) DO UPDATE SET "
                    "qty=excluded.qty, expiry=CASE WHEN excluded.expiry != '' THEN excluded.expiry ELSE expiry END",
                    (no, item_no, lot_no, serial_no, expiry, qty))
            cx.execute("UPDATE wh_plate SET updated_ts=?, dirty=1 WHERE no=?", (now_ts(), no))

    def plate_stock(self, bin: str = "", item_no: str = "",
                    statuses: tuple[str, ...] = ("stored", "staged")) -> list[dict]:
        """Lines of the plates that are in a bin (stored, or staged for shipping), with their bin."""
        sql = ("SELECT p.no AS plate_no, p.bin, p.status, p.kind, p.parent, l.item_no, l.lot_no, l.serial_no, "
               "l.expiry, l.qty FROM wh_plate p JOIN wh_plate_line l ON l.plate_no = p.no "
               f"WHERE l.qty > 0 AND p.status IN ({', '.join('?' * len(statuses))})")
        args: list = list(statuses)
        if bin:
            sql += " AND p.bin=?"
            args.append(bin)
        if item_no:
            sql += " AND l.item_no=?"
            args.append(item_no)
        return self._rows(sql + " ORDER BY p.bin, l.item_no, l.expiry, p.no", tuple(args))

    def add_plate_event(self, plate_no: str, kind: str, badge: str = "", bin: str = "", item_no: str = "",
                        qty: float = 0.0, note: str = "") -> None:
        self._exec("INSERT INTO wh_plate_event (ts, plate_no, kind, badge, bin, item_no, qty, note) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (now_ts(), plate_no, kind, badge, bin, item_no, qty, note))

    def plate_events(self, plate_no: str, limit: int = 40) -> list[dict]:
        return self._rows("SELECT * FROM wh_plate_event WHERE plate_no=? ORDER BY id DESC LIMIT ?", (plate_no, limit))

    def plate_count(self) -> int:
        return int(self._rows("SELECT COUNT(*) AS n FROM wh_plate")[0]["n"])

    def mark_plate_synced(self, no: str, updated_ts: str = "") -> None:
        """Business Central has the plate as it was at updated_ts; a change since then stays to be sent."""
        if updated_ts:
            self._exec("UPDATE wh_plate SET dirty=0 WHERE no=? AND updated_ts=?", (no, updated_ts))
        else:
            self._exec("UPDATE wh_plate SET dirty=0 WHERE no=?", (no,))

    def seed_plates(self, plates: list[dict]) -> None:
        """Insert plates with their lines in one transaction (the demo's pallets, or the plates
        taken back from Business Central). Each: the wh_plate fields plus "lines"."""
        ts = now_ts()
        with self._conn() as cx:
            for p in plates:
                row = {"no": "", "kind": "pallet", "status": "stored", "bin": "", "parent": "", "document_no": "",
                       "source_type": "", "badge": "", "created_ts": ts, "updated_ts": ts, "dirty": 1}
                row.update({k: v for k, v in p.items() if k not in ("lines", "event")})
                cx.execute(f"INSERT OR REPLACE INTO wh_plate ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                           tuple(row.values()))
                for ln in p.get("lines", []):
                    cx.execute("INSERT OR REPLACE INTO wh_plate_line (plate_no, item_no, lot_no, serial_no, expiry, qty) "
                               "VALUES (?, ?, ?, ?, ?, ?)",
                               (row["no"], ln["item_no"], ln.get("lot_no", ""), ln.get("serial_no", ""),
                                ln.get("expiry", ""), ln["qty"]))
                cx.execute("INSERT INTO wh_plate_event (ts, plate_no, kind, bin, note) VALUES (?, ?, ?, ?, ?)",
                           (ts, row["no"], p.get("event", "created"), row["bin"], ""))

    def set_counter(self, name: str, value: int) -> None:
        self._exec("INSERT INTO wh_counter (name, value) VALUES (?, ?) "
                   "ON CONFLICT(name) DO UPDATE SET value = MAX(value, excluded.value)", (name, value))

    def reset_plates(self) -> None:
        with self._conn() as cx:
            for t in ("wh_plate", "wh_plate_line", "wh_plate_event"):
                cx.execute(f"DELETE FROM {t}")
            cx.execute("DELETE FROM wh_counter WHERE name IN ('plate', 'sscc')")

    # ---- exceptions ----------------------------------------------------------
    def add_exception(self, kind: str, bin: str = "", item_no: str = "", qty: float = 0.0,
                      task_id: str = "", badge: str = "", note: str = "") -> dict:
        row = {"id": uuid.uuid4().hex[:12], "ts": now_ts(), "kind": kind, "bin": bin, "item_no": item_no,
               "qty": qty, "task_id": task_id, "badge": badge, "note": note, "resolved": 0}
        self._exec(
            "INSERT INTO wh_exception (id, ts, kind, bin, item_no, qty, task_id, badge, note, resolved) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", tuple(row.values()),
        )
        return row

    def exceptions(self, open_only: bool = True, since: str = "") -> list[dict]:
        sql = "SELECT * FROM wh_exception WHERE ts >= ?"
        if open_only:
            sql += " AND resolved=0"
        return self._rows(sql + " ORDER BY ts DESC", (since,))

    def resolve_exceptions(self, kind: str, bin: str, item_no: str) -> None:
        self._exec(
            "UPDATE wh_exception SET resolved=1 WHERE kind=? AND bin=? AND item_no=? AND resolved=0",
            (kind, bin, item_no),
        )

    # ---- dock appointments (planner-pinned door and time) ----------------------
    def pin_appointment(self, appt_id: str, door: str, start_ts: str) -> None:
        self._exec(
            "INSERT OR REPLACE INTO wh_appointment (id, door, start_ts) VALUES (?, ?, ?)",
            (appt_id, door, start_ts),
        )

    def unpin_appointment(self, appt_id: str) -> None:
        self._exec("DELETE FROM wh_appointment WHERE id=?", (appt_id,))

    def pinned_appointments(self) -> dict[str, dict]:
        return {r["id"]: r for r in self._rows("SELECT * FROM wh_appointment")}

    # ---- demo overrides (rankings / limits applied without Business Central) ----
    def set_override(self, kind: str, key: str, value: str) -> None:
        self._exec("INSERT OR REPLACE INTO wh_override (kind, key, value) VALUES (?, ?, ?)", (kind, key, value))

    def overrides(self, kind: str) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self._rows("SELECT key, value FROM wh_override WHERE kind=?", (kind,))}

    # ---- maintenance -----------------------------------------------------------
    def reset_work(self) -> None:
        """Drop all waves, tasks, exceptions and pins (demo reset). Workers stay."""
        with self._conn() as cx:
            for t in ("wh_wave", "wh_task", "wh_exception", "wh_appointment", "wh_override", "wh_receipt",
                      "wh_plate", "wh_plate_line", "wh_plate_event", "wh_counter"):
                cx.execute(f"DELETE FROM {t}")
