"""Stateless agent dispatcher.

The core of light-hermes. Every call to ``step()`` is a pure function of the database
contents. Read the latest state, plan one action via the model, execute the action with
the registered tool, append the new state. Exit.

Intended to be called from a systemd timer every N seconds. If the process crashes
mid-step the database is still consistent — the next tick picks up from the last
successfully written state.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from light_hermes.db import append_state, connect, latest_state


class Planner(Protocol):
    """A planner turns (state, available_tools) into the next action to execute."""

    def plan(self, state: dict[str, Any], tools: list[str]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Step:
    """A single dispatcher step — one (read, plan, execute, write) cycle."""

    agent_id: str
    new_state_id: int
    action_name: str
    terminal: bool


class Dispatcher:
    """Read-one-step dispatcher. ~90 LoC of load-bearing logic.

    Thread-safe per-process. For multi-process parallelism use one dispatcher per
    worktree with distinct agent_ids.
    """

    def __init__(
        self,
        db_path: str,
        planner: Planner,
        tools: dict[str, Callable[..., Any]],
    ) -> None:
        self._db_path = db_path
        self._planner = planner
        self._tools = tools

    def step(self, agent_id: str, initial_state: dict[str, Any] | None = None) -> Step:
        """Advance ``agent_id`` by exactly one action. Returns what happened."""
        conn = connect(self._db_path)
        try:
            latest = latest_state(conn, agent_id)
            if latest is None:
                state = initial_state or {"messages": [], "done": False}
                parent_id: int | None = None
            else:
                parent_id, state = latest

            if state.get("done"):
                return Step(agent_id, parent_id or 0, "noop", terminal=True)

            action = self._planner.plan(state, list(self._tools.keys()))
            action_name = action.get("tool", "respond")

            if action_name == "respond":
                new_state = self._respond(state, action)
            elif action_name in self._tools:
                new_state = self._invoke_tool(state, action, action_name)
            else:
                new_state = self._error(state, f"unknown tool: {action_name}")

            new_id = append_state(conn, agent_id, new_state, parent_id=parent_id)
            return Step(agent_id, new_id, action_name, terminal=new_state.get("done", False))
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # state transitions — kept small and explicit so they're easy to read
    # ------------------------------------------------------------------

    def _invoke_tool(
        self, state: dict[str, Any], action: dict[str, Any], tool_name: str
    ) -> dict[str, Any]:
        tool = self._tools[tool_name]
        try:
            result = tool(**action.get("args", {}))
            ok = True
            payload = result
        except Exception as exc:  # noqa: BLE001 — capture tool failures in trace
            ok = False
            payload = {"error": type(exc).__name__, "detail": str(exc)}

        messages = list(state.get("messages", []))
        messages.append(
            {
                "role": "tool",
                "tool": tool_name,
                "ok": ok,
                "result": payload,
                "args": action.get("args", {}),
            }
        )
        return {**state, "messages": messages}

    def _respond(self, state: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
        messages = list(state.get("messages", []))
        messages.append({"role": "assistant", "content": action.get("text", "")})
        return {**state, "messages": messages, "done": True}

    def _error(self, state: dict[str, Any], reason: str) -> dict[str, Any]:
        messages = list(state.get("messages", []))
        messages.append({"role": "system", "content": f"dispatcher_error: {reason}"})
        return {**state, "messages": messages, "done": True}

    def trace(self, agent_id: str) -> list[dict[str, Any]]:
        """Return the full message trace for ``agent_id``. Read-only."""
        conn = connect(self._db_path)
        try:
            cur = conn.execute(
                "SELECT state FROM agent_state WHERE agent_id=? ORDER BY id ASC",
                (agent_id,),
            )
            return [json.loads(row[0]) for row in cur.fetchall()]
        finally:
            conn.close()
