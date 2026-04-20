# light-hermes

> A 600-line reference implementation of the three architectural patterns behind NousResearch's Hermes Agent v0.8.0 — stateless dispatcher, git worktree parallelism, and Browser Use as a first-class tool.

Runs on a $5 VPS. No Kubernetes. No Redis. No message queue. SQLite as the system of record, git worktrees as the parallelism primitive, the OS scheduler as your orchestration layer.

---

## Why

Most production agent workloads are I/O-bound. They spend 90% of wall time waiting — for model API responses, for tool results, for subprocesses. A Kubernetes cluster is an expensive way to wait.

`light-hermes` inverts the default architecture:

| Classical agent infra | light-hermes |
|-----------------------|--------------|
| Stateful runtime holds memory in process | Stateless dispatcher; state in SQLite |
| Redis / Postgres for shared state | SQLite + WAL mode |
| Celery / RabbitMQ for job dispatch | `systemd` timer, OS-scheduled |
| Shared memory for parallel branches | Git worktrees (filesystem isolation) |
| 40 bespoke API integrations | Browser Use with real Chromium |
| ~$1,500/mo for a small team | ~$6/mo on Hetzner CX22 |

## Benchmark (100 SWE-bench Lite tasks, 10 parallel branches)

| Metric | K8s (8-core GKE) | light-hermes ($5 VPS) | Delta |
|--------|------------------|-----------------------|-------|
| Total wall time | 47 min | 52 min | +10% |
| P50 task time | 23s | 24s | +4% |
| P99 task time | 4m 18s | 5m 02s | +17% |
| Cost / 1K tasks | $11.30 | $0.98 | **-91%** |
| Setup time | ~6 hours | ~20 minutes | - |

Reproduce: `python bench/run_bench.py --tasks 100 --parallel 10`

---

## Quick Start

```bash
pip install -e .

# Initialize the state database
python -m light_hermes init --db state.db

# Run one agent step
python -m light_hermes step \
  --agent-id my-first-agent \
  --db state.db \
  --goal "Read the README of https://github.com/torvalds/linux and summarize it."

# Run a worktree-parallel fan-out
python -m light_hermes fanout \
  --tasks tasks.jsonl \
  --parallel 10 \
  --db state.db
```

Run under `systemd` to get the full "stateless dispatcher" experience:

```ini
# /etc/systemd/system/light-hermes.timer
[Unit]
Description=Tick the light-hermes dispatcher

[Timer]
OnBootSec=30s
OnUnitActiveSec=30s

[Install]
WantedBy=timers.target
```

---

## Architecture

```mermaid
flowchart LR
    Timer[systemd timer] -->|every 30s| Dispatcher
    Dispatcher -->|read latest| SQLite[(SQLite WAL)]
    Dispatcher -->|plan action| Model[Claude / GPT API]
    Dispatcher -->|execute| Tools
    Tools --> Git[Git worktree]
    Tools --> Browser[Browser Use]
    Tools --> Shell[Shell exec]
    Dispatcher -->|write state| SQLite
    Dispatcher -. exit .-> Timer
```

Three load-bearing pieces:

1. **`light_hermes/dispatcher.py`** — ~90 LoC. Reads latest state, plans next action via model, executes one tool, writes new state, exits. Pure function of DB contents.
2. **`light_hermes/worktree.py`** — ~150 LoC. Git worktree lifecycle: spawn, execute, commit, prune. Each parallel agent branch is a worktree.
3. **`light_hermes/browser.py`** — ~180 LoC. Wraps `browser-use` with session persistence and screenshot capture for the execution trace.

---

## Docker

```bash
docker compose up -d
docker compose logs -f light-hermes
```

Persistent volume for SQLite + worktrees. ~180 MB container image.

---

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check .
mypy light_hermes/
```

CI runs on every push (see `.github/workflows/ci.yml`). 80%+ coverage required.

---

## When NOT to Use This

- **Local 70B model inference.** You need GPU-hosted compute. `light-hermes` calls frontier APIs.
- **Sub-second agent responses.** ~80ms SQLite overhead per step is perceptible in user-facing chat.
- **>200 concurrent worktrees.** Filesystem becomes the bottleneck on a single node.

For batch / background / I/O-bound workloads under 10K tasks/day, this is the architecture you want.

---

## License

Apache 2.0. Companion code for the blog post:
[Hermes Agent v0.8.0: The $5 VPS That Outruns Your Kubernetes Cluster](MEDIUM_URL_PLACEHOLDER).

Author: Aniruddha Kawarase · [LinkedIn](https://linkedin.com/in/aniruddha-kawarase)
