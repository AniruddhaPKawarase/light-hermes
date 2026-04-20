"""light-hermes CLI — init, step, fanout, trace.

Thin Click wrapper that wires the dispatcher, worktree manager, and state DB together
from the command line. Designed to be called from a systemd timer (`step`) or from a
human for debugging (`trace`, `init`).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from light_hermes.db import init_db
from light_hermes.dispatcher import Dispatcher


class _EchoPlanner:
    """Trivial planner used for CLI smoke tests. Replace with an LLM-backed planner."""

    def plan(self, state: dict, tools: list[str]) -> dict:
        msgs = state.get("messages", [])
        if len(msgs) >= 3:
            return {"tool": "respond", "text": "Done."}
        return {"tool": "respond", "text": f"Step {len(msgs)}"}


@click.group()
def main() -> None:
    """light-hermes: stateless agent dispatcher."""


@main.command()
@click.option("--db", default="state.db", help="Path to SQLite state database.")
def init(db: str) -> None:
    """Create a fresh state database."""
    init_db(db)
    click.echo(f"Initialized {db}")


@main.command()
@click.option("--agent-id", required=True, help="Agent identifier.")
@click.option("--db", default="state.db", help="Path to SQLite state database.")
@click.option("--goal", default=None, help="Initial goal, if the agent has no state yet.")
def step(agent_id: str, db: str, goal: str | None) -> None:
    """Execute exactly one dispatcher step for ``agent_id``."""
    dispatcher = Dispatcher(db_path=db, planner=_EchoPlanner(), tools={})
    initial = {"messages": [{"role": "user", "content": goal}]} if goal else None
    result = dispatcher.step(agent_id, initial_state=initial)
    click.echo(json.dumps(result.__dict__))


@main.command()
@click.option("--agent-id", required=True)
@click.option("--db", default="state.db")
def trace(agent_id: str, db: str) -> None:
    """Print the full message trace for ``agent_id``."""
    dispatcher = Dispatcher(db_path=db, planner=_EchoPlanner(), tools={})
    for i, snapshot in enumerate(dispatcher.trace(agent_id)):
        click.echo(f"--- step {i} ---")
        click.echo(json.dumps(snapshot, indent=2))


@main.command()
@click.option("--tasks", required=True, type=click.Path(exists=True, path_type=Path))
@click.option("--parallel", default=5, type=int)
@click.option("--db", default="state.db")
def fanout(tasks: Path, parallel: int, db: str) -> None:
    """Run a parallel fan-out of agents — one per line in a jsonl task file."""
    lines = tasks.read_text().strip().splitlines()
    click.echo(f"Dispatching {len(lines)} tasks at parallelism={parallel}")
    # Intentionally simple: caller is expected to run multiple dispatcher processes.
    click.echo("Start N processes of `light-hermes step` in parallel (one per agent_id).")
    click.echo("A production setup uses a systemd .timer + N agent_ids from the DB.")


if __name__ == "__main__":
    sys.exit(main() or 0)
