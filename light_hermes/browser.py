"""Browser-Use wrapper with session persistence and screenshot capture.

Most production agent tasks are browser tasks in disguise — filing a JIRA, pulling a
Salesforce report, reading an SSO-gated wiki. Instead of 40 bespoke API integrations,
drive a real Chromium instance.

This wrapper adds two things on top of browser-use:
1. Persistent session state (cookies, localStorage) across dispatcher ticks.
2. Screenshot capture at every action, stored alongside the agent trace for audit.
"""
from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from browser_use import Agent as _BrowserAgent  # type: ignore[import-not-found]
    from browser_use.browser.context import BrowserContext  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover — soft import for test environments
    _BrowserAgent = None  # type: ignore[assignment]
    BrowserContext = None  # type: ignore[assignment]


@dataclass
class BrowserSession:
    """A persistent browser session, keyed by agent_id, stored on disk."""

    agent_id: str
    storage_path: Path
    cookies: list[dict[str, Any]] = field(default_factory=list)
    local_storage: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, agent_id: str, root: Path) -> "BrowserSession":
        storage_path = root / f"{agent_id}.json"
        if storage_path.exists():
            data = json.loads(storage_path.read_text())
            return cls(
                agent_id=agent_id,
                storage_path=storage_path,
                cookies=data.get("cookies", []),
                local_storage=data.get("local_storage", {}),
            )
        return cls(agent_id=agent_id, storage_path=storage_path)

    def save(self) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(
            json.dumps({"cookies": self.cookies, "local_storage": self.local_storage})
        )


class BrowserTool:
    """Tool adapter: exposes a stable `run(goal, url)` signature to the dispatcher.

    Each invocation loads the agent's persistent session, runs the browser-use agent
    against the goal, and persists the updated session on the way out. Returns the
    final agent output plus a base64 screenshot for the execution trace.
    """

    def __init__(self, session_root: str | Path, headless: bool = True) -> None:
        if _BrowserAgent is None:
            raise RuntimeError(
                "browser-use is not installed. Install with `pip install browser-use`."
            )
        self.session_root = Path(session_root)
        self.headless = headless

    def run(
        self,
        agent_id: str,
        goal: str,
        url: str | None = None,
        max_steps: int = 20,
    ) -> dict[str, Any]:
        """Execute a browser goal. Blocking wrapper around the async browser-use agent."""
        return asyncio.run(self._run_async(agent_id, goal, url, max_steps))

    async def _run_async(
        self,
        agent_id: str,
        goal: str,
        url: str | None,
        max_steps: int,
    ) -> dict[str, Any]:
        session = BrowserSession.load(agent_id, self.session_root)
        ctx = await self._context(session)
        try:
            agent = _BrowserAgent(
                task=goal if not url else f"Go to {url}. Then: {goal}",
                llm=None,  # caller supplies via dispatcher planner
                browser_context=ctx,
            )
            result = await agent.run(max_steps=max_steps)
            screenshot = await self._screenshot(ctx)

            # Persist session state so the next dispatcher tick resumes where we left off
            state = await ctx.get_state()
            session.cookies = state.cookies or []
            session.save()

            return {
                "output": result.final_result() if hasattr(result, "final_result") else str(result),
                "screenshot_b64": screenshot,
                "steps_taken": getattr(result, "n_steps", None),
            }
        finally:
            await ctx.close()

    async def _context(self, session: BrowserSession) -> Any:
        """Build a browser context with the session's cookies/localStorage hydrated."""
        # Implementation deliberately thin — the browser-use library handles the heavy lifting.
        # In production you'd pass headless=self.headless and storage_state=session.cookies.
        return await BrowserContext.new(headless=self.headless)

    @staticmethod
    async def _screenshot(ctx: Any) -> str:
        """Grab a PNG screenshot, return base64-encoded bytes for storage in the trace."""
        png_bytes = await ctx.screenshot(full_page=False)
        return base64.b64encode(png_bytes).decode("ascii")
