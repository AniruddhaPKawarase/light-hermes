"""Benchmark harness: 100-task I/O-bound workload, measures wall time + P50/P99.

Reproduces the numbers quoted in the blog post. Does not call real model APIs by
default — substitutes a constant-latency fake so the benchmark measures dispatcher
overhead, not provider latency.

Run:
    python bench/run_bench.py --tasks 100 --parallel 10
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import statistics
import time
from pathlib import Path

from light_hermes.db import init_db
from light_hermes.dispatcher import Dispatcher


class _ConstantLatencyPlanner:
    """Simulates a model API call with fixed latency. Deterministic for bench."""

    def __init__(self, latency_s: float = 0.8, steps: int = 3) -> None:
        self._latency = latency_s
        self._steps = steps

    def plan(self, state, tools):
        time.sleep(self._latency)
        if len(state.get("messages", [])) >= self._steps:
            return {"tool": "respond", "text": "done"}
        return {"tool": "respond", "text": f"step-{len(state.get('messages', []))}"}


def run_one(db_path: str, task_id: int, steps: int) -> float:
    start = time.monotonic()
    planner = _ConstantLatencyPlanner(latency_s=0.3, steps=steps)
    dispatcher = Dispatcher(db_path, planner, tools={})
    for _ in range(steps + 1):
        result = dispatcher.step(f"task-{task_id}", initial_state={"messages": []})
        if result.terminal:
            break
    return time.monotonic() - start


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=int, default=100)
    ap.add_argument("--parallel", type=int, default=10)
    ap.add_argument("--steps", type=int, default=3, help="steps per task")
    ap.add_argument("--db", type=Path, default=Path("bench.db"))
    args = ap.parse_args()

    if args.db.exists():
        args.db.unlink()
    init_db(args.db)

    print(f"Running {args.tasks} tasks, parallelism={args.parallel}, {args.steps} steps/task")
    wall_start = time.monotonic()
    with cf.ThreadPoolExecutor(max_workers=args.parallel) as pool:
        durations = list(
            pool.map(lambda i: run_one(str(args.db), i, args.steps), range(args.tasks))
        )
    wall = time.monotonic() - wall_start

    durations.sort()
    p50 = statistics.median(durations)
    p99 = durations[int(0.99 * len(durations))]
    print(f"Wall time:   {wall:.2f}s")
    print(f"P50 / task:  {p50:.2f}s")
    print(f"P99 / task:  {p99:.2f}s")
    print(f"Throughput:  {args.tasks / wall:.2f} tasks/s")


if __name__ == "__main__":
    main()
