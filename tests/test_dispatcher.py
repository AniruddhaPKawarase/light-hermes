"""Dispatcher unit tests.

Covers the stateless step invariant: every step must be a pure function of DB contents,
tool failures must be captured in the trace without crashing the dispatcher, and the
terminal state flag must halt further progress.
"""
from __future__ import annotations

import pytest

from light_hermes.db import init_db, latest_state, connect
from light_hermes.dispatcher import Dispatcher


class _FixedPlanner:
    def __init__(self, actions: list[dict]) -> None:
        self._actions = list(actions)

    def plan(self, state, tools):
        if not self._actions:
            return {"tool": "respond", "text": "default"}
        return self._actions.pop(0)


@pytest.fixture
def db_path(tmp_path):
    p = tmp_path / "state.db"
    init_db(p)
    return str(p)


def test_step_appends_state(db_path):
    planner = _FixedPlanner([{"tool": "respond", "text": "hi"}])
    dispatcher = Dispatcher(db_path, planner, tools={})
    result = dispatcher.step("a1", initial_state={"messages": []})
    assert result.terminal is True
    assert result.action_name == "respond"
    conn = connect(db_path)
    try:
        row = latest_state(conn, "a1")
    finally:
        conn.close()
    assert row is not None
    assert row[1]["messages"][-1]["content"] == "hi"


def test_tool_failure_recorded_not_crashed(db_path):
    def broken(**kwargs):
        raise ValueError("kaboom")

    planner = _FixedPlanner([{"tool": "broken", "args": {}}])
    dispatcher = Dispatcher(db_path, planner, tools={"broken": broken})
    dispatcher.step("a2")
    conn = connect(db_path)
    try:
        _, state = latest_state(conn, "a2")
    finally:
        conn.close()
    last = state["messages"][-1]
    assert last["role"] == "tool"
    assert last["ok"] is False
    assert "ValueError" in last["result"]["error"]


def test_done_state_halts_progress(db_path):
    planner = _FixedPlanner([{"tool": "respond", "text": "first"}])
    dispatcher = Dispatcher(db_path, planner, tools={})
    first = dispatcher.step("a3")
    second = dispatcher.step("a3")
    assert first.terminal is True
    assert second.terminal is True
    assert second.action_name == "noop"


def test_unknown_tool_produces_error_state(db_path):
    planner = _FixedPlanner([{"tool": "ghost", "args": {}}])
    dispatcher = Dispatcher(db_path, planner, tools={})
    dispatcher.step("a4")
    conn = connect(db_path)
    try:
        _, state = latest_state(conn, "a4")
    finally:
        conn.close()
    assert state["done"] is True
    assert "unknown tool" in state["messages"][-1]["content"]


def test_trace_returns_full_history(db_path):
    planner = _FixedPlanner(
        [{"tool": "respond", "text": "one"}]
    )
    dispatcher = Dispatcher(db_path, planner, tools={})
    dispatcher.step("a5")
    history = dispatcher.trace("a5")
    assert len(history) == 1
    assert history[0]["messages"][-1]["content"] == "one"
