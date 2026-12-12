"""SQLite-Persistenz fürs Pipeline-Dashboard: Run-Historie + Schedules.

Eigene kleine DB (dashboard.db, gitignored wie alle anderen lokalen Datenstände) --
bewusst getrennt von PostGIS/DATABASE_URL, da dieses Dashboard nur lokal auf der
ETL-Maschine läuft und nichts mit den deployten Karten-Instanzen zu tun hat.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).resolve().parent / "dashboard.db"
_lock = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline TEXT NOT NULL,
    params_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    triggered_by TEXT NOT NULL DEFAULT 'manual',
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS run_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    step_index INTEGER NOT NULL,
    script TEXT NOT NULL,
    label TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    started_at TEXT,
    finished_at TEXT,
    log TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_run_steps_run_id ON run_steps(run_id);
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline TEXT NOT NULL,
    params_json TEXT NOT NULL,
    cron_expr TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_run_at TEXT
);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock, _connect() as conn:
        conn.executescript(_SCHEMA)


# --- Runs ---

def create_run(pipeline: str, params: dict, triggered_by: str = "manual") -> int:
    with _lock, _connect() as conn:
        cur = conn.execute(
            "INSERT INTO runs (pipeline, params_json, triggered_by) VALUES (?, ?, ?)",
            (pipeline, json.dumps(params), triggered_by),
        )
        return cur.lastrowid


def add_run_steps(run_id: int, steps: list[tuple[str, str]]) -> None:
    with _lock, _connect() as conn:
        conn.executemany(
            "INSERT INTO run_steps (run_id, step_index, script, label) VALUES (?, ?, ?, ?)",
            [(run_id, i, script, label) for i, (script, label) in enumerate(steps)],
        )


def update_run_status(run_id: int, status: str, finished: bool = False) -> None:
    with _lock, _connect() as conn:
        if finished:
            conn.execute(
                "UPDATE runs SET status = ?, finished_at = datetime('now') WHERE id = ?",
                (status, run_id),
            )
        else:
            conn.execute("UPDATE runs SET status = ? WHERE id = ?", (status, run_id))


def update_step_status(run_id: int, step_index: int, status: str, start: bool = False, finish: bool = False) -> None:
    with _lock, _connect() as conn:
        if start:
            conn.execute(
                "UPDATE run_steps SET status = ?, started_at = datetime('now') "
                "WHERE run_id = ? AND step_index = ?",
                (status, run_id, step_index),
            )
        elif finish:
            conn.execute(
                "UPDATE run_steps SET status = ?, finished_at = datetime('now') "
                "WHERE run_id = ? AND step_index = ?",
                (status, run_id, step_index),
            )
        else:
            conn.execute(
                "UPDATE run_steps SET status = ? WHERE run_id = ? AND step_index = ?",
                (status, run_id, step_index),
            )


def append_step_log(run_id: int, step_index: int, line: str) -> None:
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE run_steps SET log = log || ? WHERE run_id = ? AND step_index = ?",
            (line, run_id, step_index),
        )


def get_run(run_id: int) -> Optional[dict]:
    with _lock, _connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        run = dict(row)
        run["params"] = json.loads(run.pop("params_json"))
        steps = conn.execute(
            "SELECT * FROM run_steps WHERE run_id = ? ORDER BY step_index", (run_id,)
        ).fetchall()
        run["steps"] = [dict(s) for s in steps]
        return run


def list_runs(limit: int = 50) -> list[dict]:
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT id, pipeline, params_json, status, triggered_by, started_at, finished_at "
            "FROM runs ORDER BY id DESC LIMIT ?", (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["params"] = json.loads(d.pop("params_json"))
            out.append(d)
        return out


# --- Schedules ---

def create_schedule(pipeline: str, params: dict, cron_expr: str, label: str = "") -> int:
    with _lock, _connect() as conn:
        cur = conn.execute(
            "INSERT INTO schedules (pipeline, params_json, cron_expr, label) VALUES (?, ?, ?, ?)",
            (pipeline, json.dumps(params), cron_expr, label),
        )
        return cur.lastrowid


def list_schedules() -> list[dict]:
    with _lock, _connect() as conn:
        rows = conn.execute("SELECT * FROM schedules ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["params"] = json.loads(d.pop("params_json"))
            d["enabled"] = bool(d["enabled"])
            out.append(d)
        return out


def get_schedule(schedule_id: int) -> Optional[dict]:
    with _lock, _connect() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["params"] = json.loads(d.pop("params_json"))
        d["enabled"] = bool(d["enabled"])
        return d


def delete_schedule(schedule_id: int) -> None:
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))


def mark_schedule_ran(schedule_id: int) -> None:
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE schedules SET last_run_at = datetime('now') WHERE id = ?", (schedule_id,)
        )


def set_schedule_enabled(schedule_id: int, enabled: bool) -> None:
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE schedules SET enabled = ? WHERE id = ?", (int(enabled), schedule_id)
        )
