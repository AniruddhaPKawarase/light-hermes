"""SQLite state layer for light-hermes.

The database is the entire system of record. No Redis, no Postgres, no job queue.
Every agent step is an append to ``agent_state`` with the full current state as JSON.
WAL mode allows concurrent reads from parallel worktree agents.

Schema is intentionally narrow: one table, indexed on (agent_id, id). Everything else
is derived at read time.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_state (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id    TEXT    NOT NULL,
    ts          REAL    NOT NULL,
    state       TEXT    NOT NULL,
    parent_id   INTEGER REFERENCES agent_state(id)
);
CREATE INDEX IF NOT EXISTS idx_agent_latest
    ON agent_state(agent_id, id DESC);

CREATE TABLE IF NOT EXISTS worktrees (
    worktree_id TEXT PRIMARY KEY,
    agent_id    TEXT NOT NULL,
    path        TEXT NOT NULL,
    branch      TEXT NOT NULL,
    created_ts  REAL NOT NULL,
    status      TEXT NOT NULL DEFAULT 'active'
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open a connection with WAL mode and sane defaults.

    WAL lets parallel worktree agents read concurrently without blocking writers.
    ``isolation_level=None`` means autocommit — we own transaction boundaries.
    """
    conn = sqlite3.connect(str(db_path), isolation_level=None, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: str | Path) -> None:
    """Create schema on a fresh database. Idempotent."""
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


def latest_state(conn: sqlite3.Connection, agent_id: str) -> tuple[int, dict[str, Any]] | None:
    """Return (row_id, state_dict) for the most recent state of ``agent_id``.

    O(log N) via idx_agent_latest. Returns None if the agent has no history.
    """
    cur = conn.execute(
        "SELECT id, state FROM agent_state WHERE agent_id=? ORDER BY id DESC LIMIT 1",
        (agent_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return int(row[0]), json.loads(row[1])


def append_state(
    conn: sqlite3.Connection,
    agent_id: str,
    state: dict[str, Any],
    parent_id: int | None = None,
) -> int:
    """Append a new state snapshot. Returns the new row id."""
    cur = conn.execute(
        "INSERT INTO agent_state(agent_id, ts, state, parent_id) VALUES (?,?,?,?)",
        (agent_id, time.time(), json.dumps(state), parent_id),
    )
    return int(cur.lastrowid)
