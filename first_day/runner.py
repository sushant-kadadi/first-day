"""One onboarding run, shared by the CLI, the eval harness and the MCP server."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .agent import OnboardingAgent
from .models import Session
from .policy import CommandPolicy
from .sandbox import Sandbox
from .skills import Skill, detect, render_index
from .tools import ToolBox


def run_session(
    client,
    workdir: Path,
    sandbox: Sandbox,
    session: Session,
    *,
    skills: list[Skill],
    goal: str | None = None,
    max_turns: int = 60,
    on_event: Callable[[str, str], None] | None = None,
    policy: CommandPolicy | None = None,
) -> Session:
    """Run the agent against an already-prepared workspace inside an already-started sandbox."""
    detected = detect(workdir, skills)
    toolbox = ToolBox(workdir, sandbox, session, skills=skills, policy=policy)
    agent = OnboardingAgent(
        client,
        toolbox,
        session,
        model=session.model,
        max_turns=max_turns,
        on_event=on_event,
        skills_index=render_index(skills, detected),
    )
    return agent.run(goal)
