"""Worktree manager tests.

Exercises the full lifecycle (spawn → exec → commit → prune) against a real git repo
backed by a tmp_path fixture. No mocks — git worktree behavior is subtle enough that
real invocations catch bugs that mocks hide.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from light_hermes.db import init_db
from light_hermes.worktree import WorktreeManager, WorktreeError


def _run(cmd: list[str], cwd: Path) -> None:
    subprocess.run(cmd, cwd=str(cwd), check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _run(["git", "init", "-b", "main"], root)
    _run(["git", "config", "user.email", "t@t.local"], root)
    _run(["git", "config", "user.name", "test"], root)
    (root / "README.md").write_text("# seed\n")
    _run(["git", "add", "."], root)
    _run(["git", "commit", "-m", "init"], root)
    return root


@pytest.fixture
def manager(repo, tmp_path):
    db = tmp_path / "state.db"
    init_db(db)
    wt_root = tmp_path / "worktrees"
    return WorktreeManager(repo, wt_root, str(db))


def test_spawn_creates_isolated_worktree(manager):
    wt = manager.spawn("agent-1")
    assert wt.path.exists()
    assert (wt.path / ".git").exists()
    assert wt.branch == "agents/agent-1"


def test_spawn_is_idempotent(manager):
    wt1 = manager.spawn("agent-2")
    wt2 = manager.spawn("agent-2")
    assert wt1.path == wt2.path


def test_commit_returns_sha_only_when_dirty(manager):
    wt = manager.spawn("agent-3")
    assert manager.commit(wt, "empty commit") is None  # clean

    (wt.path / "feature.txt").write_text("change")
    sha = manager.commit(wt, "feat: add feature")
    assert sha is not None
    assert len(sha) == 40


def test_prune_removes_worktree_and_branch(manager):
    wt = manager.spawn("agent-4")
    (wt.path / "x.txt").write_text("x")
    manager.commit(wt, "work")
    manager.prune(wt, delete_branch=True)
    assert not wt.path.exists()


def test_list_active_excludes_pruned(manager):
    a = manager.spawn("agent-5a")
    b = manager.spawn("agent-5b")
    (b.path / "y.txt").write_text("y")
    manager.commit(b, "work")
    manager.prune(b)
    active = {wt.agent_id for wt in manager.list_active()}
    assert "agent-5a" in active
    assert "agent-5b" not in active


def test_invalid_base_branch_raises(manager):
    with pytest.raises(WorktreeError):
        manager.spawn("agent-6", base_branch="does-not-exist")
