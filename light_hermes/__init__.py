"""light-hermes: stateless agent dispatcher with git worktree parallelism."""

from light_hermes.db import init_db, latest_state, append_state
from light_hermes.dispatcher import Dispatcher, Step
from light_hermes.worktree import WorktreeManager
from light_hermes.browser import BrowserTool

__version__ = "0.1.0"

__all__ = [
    "Dispatcher",
    "Step",
    "WorktreeManager",
    "BrowserTool",
    "init_db",
    "latest_state",
    "append_state",
]
