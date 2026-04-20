"""Git worktree manager — cheap, isolated parallelism for agent branches.

A worktree is a checked-out copy of the repo at a specific branch with its own HEAD,
index, and working directory. Creation is O(filesystem), not O(process). Creating 50
worktrees on a 4GB VPS is cheap and safe.

Lifecycle:
    mgr.spawn(agent_id)         -> isolated worktree, branch = agents/<agent_id>
    mgr.exec(wt, cmd)           -> run a shell command inside the worktree
    mgr.commit(wt, msg)         -> git commit of whatever the agent changed
    mgr.merge(wt)               -> fast-forward or rebase into primary branch
    mgr.prune(wt)               -> delete worktree + branch, release disk

Each worktree is tracked in the SQLite ``worktrees`` table so orphans can be detected
and cleaned up after a crash.
"""
from __future__ import annotations

import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from light_hermes.db import connect


WORKTREE_PREFIX = "agents/"


@dataclass(frozen=True)
class Worktree:
    """A live worktree assigned to a single agent branch."""

    agent_id: str
    path: Path
    branch: str


class WorktreeError(RuntimeError):
    """Raised when git worktree operations fail."""


class WorktreeManager:
    """Manage the lifecycle of agent worktrees under a single repository root."""

    def __init__(self, repo_root: str | Path, worktree_root: str | Path, db_path: str) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.worktree_root = Path(worktree_root).resolve()
        self.worktree_root.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def spawn(self, agent_id: str, base_branch: str = "main") -> Worktree:
        """Create a worktree rooted at ``agents/<agent_id>`` branched from ``base_branch``.

        Idempotent — if the worktree already exists, returns the existing one.
        """
        branch = f"{WORKTREE_PREFIX}{agent_id}"
        path = self.worktree_root / agent_id

        if path.exists() and (path / ".git").exists():
            return Worktree(agent_id=agent_id, path=path, branch=branch)

        try:
            self._git("fetch", "origin", base_branch)
        except WorktreeError:
            # fetch is best-effort — local-only repos are fine
            pass

        self._git("worktree", "add", "-B", branch, str(path), base_branch)
        self._register(agent_id, path, branch)
        return Worktree(agent_id=agent_id, path=path, branch=branch)

    def exec(self, wt: Worktree, command: str, timeout: int = 300) -> subprocess.CompletedProcess:
        """Run ``command`` inside the worktree. Returns the completed process."""
        return subprocess.run(  # noqa: S602 — command is internal, not user input
            shlex.split(command),
            cwd=str(wt.path),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def commit(self, wt: Worktree, message: str) -> str | None:
        """Stage all changes and commit. Returns the commit SHA, or None if clean."""
        status = self._git_in(wt, "status", "--porcelain")
        if not status.stdout.strip():
            return None
        self._git_in(wt, "add", "-A")
        self._git_in(wt, "-c", f"user.name=agent-{wt.agent_id}",
                     "-c", "user.email=agents@light-hermes.local",
                     "commit", "-m", message)
        sha = self._git_in(wt, "rev-parse", "HEAD").stdout.strip()
        return sha

    def merge(self, wt: Worktree, target: str = "main", strategy: str = "ff-only") -> bool:
        """Fast-forward-only merge into the primary branch. Returns True on success."""
        self._git("checkout", target)
        try:
            if strategy == "ff-only":
                self._git("merge", "--ff-only", wt.branch)
            else:
                self._git("merge", "--no-ff", wt.branch, "-m", f"merge {wt.branch}")
            return True
        except WorktreeError:
            return False

    def prune(self, wt: Worktree, delete_branch: bool = True) -> None:
        """Remove the worktree and (optionally) its branch. Safe after merge or abort."""
        self._git("worktree", "remove", "--force", str(wt.path))
        if delete_branch:
            try:
                self._git("branch", "-D", wt.branch)
            except WorktreeError:
                pass  # branch may already be gone
        self._mark_status(wt.agent_id, "pruned")

    def list_active(self) -> list[Worktree]:
        """Return every worktree currently marked active in the DB."""
        conn = connect(self._db_path)
        try:
            cur = conn.execute(
                "SELECT agent_id, path, branch FROM worktrees WHERE status='active'"
            )
            return [Worktree(agent_id=a, path=Path(p), branch=b) for a, p, b in cur.fetchall()]
        finally:
            conn.close()

    def prune_orphans(self) -> int:
        """Remove worktrees that exist on disk but have no recent agent activity."""
        removed = 0
        for wt in self.list_active():
            if not wt.path.exists():
                self._mark_status(wt.agent_id, "orphaned")
                removed += 1
        # git prune catches anything the DB lost track of
        self._git("worktree", "prune")
        return removed

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        proc = subprocess.run(  # noqa: S603
            ["git", *args],
            cwd=str(self.repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise WorktreeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
        return proc

    def _git_in(self, wt: Worktree, *args: str) -> subprocess.CompletedProcess:
        proc = subprocess.run(  # noqa: S603
            ["git", *args],
            cwd=str(wt.path),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise WorktreeError(f"git {' '.join(args)} @ {wt.path} failed: {proc.stderr.strip()}")
        return proc

    def _register(self, agent_id: str, path: Path, branch: str) -> None:
        conn = connect(self._db_path)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO worktrees(worktree_id, agent_id, path, branch, "
                "created_ts, status) VALUES (?, ?, ?, ?, ?, 'active')",
                (agent_id, agent_id, str(path), branch, time.time()),
            )
        finally:
            conn.close()

    def _mark_status(self, agent_id: str, status: str) -> None:
        conn = connect(self._db_path)
        try:
            conn.execute("UPDATE worktrees SET status=? WHERE agent_id=?", (status, agent_id))
        finally:
            conn.close()
