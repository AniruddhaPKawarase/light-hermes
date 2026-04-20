"""State DB integrity tests."""
from __future__ import annotations

from light_hermes.db import append_state, connect, init_db, latest_state


def test_latest_state_returns_most_recent(tmp_path):
    db = tmp_path / "s.db"
    init_db(db)
    conn = connect(db)
    try:
        a = append_state(conn, "agent-x", {"step": 1})
        b = append_state(conn, "agent-x", {"step": 2})
        assert b > a
        row_id, state = latest_state(conn, "agent-x")
        assert row_id == b
        assert state["step"] == 2
    finally:
        conn.close()


def test_latest_state_none_for_missing_agent(tmp_path):
    db = tmp_path / "s.db"
    init_db(db)
    conn = connect(db)
    try:
        assert latest_state(conn, "nobody") is None
    finally:
        conn.close()


def test_concurrent_agents_isolated(tmp_path):
    db = tmp_path / "s.db"
    init_db(db)
    conn = connect(db)
    try:
        append_state(conn, "a", {"msg": "a1"})
        append_state(conn, "b", {"msg": "b1"})
        append_state(conn, "a", {"msg": "a2"})
        assert latest_state(conn, "a")[1]["msg"] == "a2"
        assert latest_state(conn, "b")[1]["msg"] == "b1"
    finally:
        conn.close()
