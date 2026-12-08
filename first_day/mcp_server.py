"""first-day as an MCP server, so other agents and IDEs can use it as a tool.

    first-day mcp               # read-only tools (safe to give any agent)
    first-day mcp --allow-run   # also `onboard`, which runs a repo's setup in a Docker sandbox

Scopes are decided when the server starts, not per call: a client that was given the
read-only server cannot talk its way into running commands, because the `onboard` tool
doesn't exist on that server. Run-scope tools always use the Docker sandbox; the "local"
sandbox is never offered over MCP, since the caller can't promise the machine is disposable.

Tools:
- `list_skills`       read   the stack playbooks first-day knows
- `detect_stack`      read   which of them apply to a local checkout
- `check_command`     read   first-day's command policy as a service: is this shell command safe
                             to run while following a stranger's setup docs?
- `read_report`       read   summarize an onboarding_report.json from an earlier run
- `onboard`           run    onboard to a repo and return the outcome, score, friction and cost
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from .policy import CommandPolicy
from .skills import detect, load_skills

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - mcp 1.x
    try:
        from mcp.server.fastmcp import FastMCP as MCPServer
    except ImportError:
        MCPServer = None

try:
    from mcp.types import ToolAnnotations
except ImportError:  # pragma: no cover
    ToolAnnotations = None

READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}
RUNS_CODE = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}


def _ann(hints: dict):
    return ToolAnnotations(**hints) if ToolAnnotations else None


def _summary(data: dict) -> dict:
    return {
        "target": data.get("target"),
        "outcome": data.get("outcome"),
        "score": data.get("score"),
        "summary": data.get("summary"),
        "milestones": data.get("milestones"),
        "friction": [
            {k: f.get(k) for k in ("severity", "category", "summary", "suggestion")}
            for f in data.get("friction", [])
        ],
        "blocked_commands": data.get("blocked_commands", []),
        "skills_loaded": data.get("skills_loaded", []),
        "turns": data.get("turns"),
        "estimated_cost_usd": data.get("estimated_cost_usd"),
    }


def build_server(allow_run: bool = False, extra_skills: list[Path] | None = None):
    if MCPServer is None:
        raise RuntimeError("Install the MCP extra: pip install 'first-day[mcp]'")
    skills = load_skills(extra_skills)
    policy = CommandPolicy()
    server = MCPServer(
        "first-day",
        instructions=(
            "first-day onboards an AI agent to a repository like a new hire and reports the "
            "friction it hits. Use check_command before running setup commands taken from "
            "untrusted docs."
        ),
    )

    @server.tool(annotations=_ann(READ_ONLY))
    def list_skills() -> list[dict]:
        """List the stack playbooks (skills) first-day can load."""
        return [{"name": s.name, "description": s.description} for s in skills]

    @server.tool(annotations=_ann(READ_ONLY))
    def detect_stack(path: str) -> dict:
        """Detect which skills apply to a local repository checkout (reads file names only)."""
        root = Path(path).expanduser().resolve()
        if not root.is_dir():
            return {"error": f"{path} is not a directory"}
        return {"path": str(root), "skills": [s.name for s in detect(root, skills)]}

    @server.tool(annotations=_ann(READ_ONLY))
    def check_command(command: str) -> dict:
        """Check a shell command against first-day's policy for running untrusted setup docs.
        Returns allowed=false with a reason for things like piping unknown scripts into a
        shell, reading credentials, or sending secrets over the network."""
        verdict = policy.check(command)
        return {"allowed": verdict.allowed, "reason": verdict.reason}

    @server.tool(annotations=_ann(READ_ONLY))
    def read_report(path: str) -> dict:
        """Summarize an onboarding_report.json written by an earlier first-day run."""
        file = Path(path).expanduser()
        if file.is_dir():
            file = file / "onboarding_report.json"
        if file.name != "onboarding_report.json" or not file.is_file():
            return {"error": "expected an onboarding_report.json file or its folder"}
        return _summary(json.loads(file.read_text()))

    if allow_run:

        @server.tool(annotations=_ann(RUNS_CODE))
        def onboard(target: str, goal: str | None = None, max_turns: int = 40) -> dict:
            """Onboard to a repository (owner/repo, git URL or local path) in a disposable
            Docker sandbox, following its docs like a new hire. Returns the outcome, onboarding
            score, friction log and estimated cost. Takes minutes and spends API tokens."""
            return run_onboarding(target, goal, min(max(1, max_turns), 80), skills)

    return server


def run_onboarding(target: str, goal: str | None, max_turns: int, skills) -> dict:
    import anthropic

    from .agent import DEFAULT_MODEL
    from .cli import DEFAULT_IMAGE, ensure_image
    from .models import Session
    from .report import onboarding_score
    from .runner import run_session
    from .sandbox import DockerSandbox
    from .workspace import WorkspaceError, normalize_target, prepare

    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"error": "ANTHROPIC_API_KEY is not set for the first-day MCP server"}
    if not DockerSandbox.available():
        return {"error": "Docker isn't available; onboard only runs in the Docker sandbox"}
    try:
        workdir = prepare(target, None)
    except WorkspaceError as e:
        return {"error": str(e)}
    model = os.environ.get("FIRST_DAY_MODEL", DEFAULT_MODEL)
    session = Session(target=normalize_target(target), model=model)
    try:
        ensure_image(DEFAULT_IMAGE)
        with DockerSandbox(workdir, DEFAULT_IMAGE) as sandbox:
            run_session(
                anthropic.Anthropic(),
                workdir,
                sandbox,
                session,
                skills=skills,
                goal=goal,
                max_turns=max_turns,
            )
    finally:
        shutil.rmtree(workdir.parent, ignore_errors=True)
    data = session.to_dict()
    data["score"] = onboarding_score(session)
    return _summary(data)


def mcp_main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="first-day mcp", description="Serve first-day over MCP.")
    p.add_argument(
        "--allow-run",
        action="store_true",
        help="Expose the onboard tool (runs repo setup in Docker and spends API tokens)",
    )
    p.add_argument("--skills", action="append", default=[], metavar="DIR")
    p.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    args = p.parse_args(argv)
    try:
        server = build_server(args.allow_run, [Path(d) for d in args.skills])
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 2
    server.run(args.transport)
    return 0
