"""The tools the agent can use, plus their JSON schemas for Claude."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .models import CATEGORIES, MILESTONES, SEVERITIES, FrictionItem, Session, StepRecord
from .policy import CommandPolicy
from .sandbox import Sandbox
from .skills import Skill

MAX_FILE_CHARS = 30_000
MAX_LIST_ENTRIES = 400
MAX_SEARCH_HITS = 60
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target"}
DOC_HINTS = ("readme", "contributing", "setup", "install", "getting", "develop", "onboard", "docs/")

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "list_dir",
        "description": "List files and folders at a path inside the repository.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path relative to the repo root. Use '.' for the root.",
                },
                "recursive": {"type": "boolean", "description": "List up to 3 levels deep."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "read_file",
        "description": "Read a text file inside the repository.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path relative to the repo root."}
            },
            "required": ["path"],
        },
    },
    {
        "name": "search",
        "description": "Search file contents in the repository with a regular expression.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "glob": {"type": "string", "description": "Optional filename filter, e.g. '*.md'."},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "run_command",
        "description": (
            "Run a shell command from the repository root inside the sandbox, exactly as a new "
            "engineer following the docs would. Returns the exit code and output."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout_seconds": {"type": "integer", "description": "Default 600, max 1800."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "load_skill",
        "description": (
            "Load the playbook for a stack (e.g. 'python', 'bazel') listed under Skills in your "
            "instructions. Do this before running the first command for that stack."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "log_friction",
        "description": (
            "Record something that slowed you down, confused you, or blocked you. Log every "
            "issue a real new hire would have had to ask a teammate about."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": list(CATEGORIES)},
                "severity": {"type": "string", "enum": list(SEVERITIES)},
                "summary": {"type": "string", "description": "One line."},
                "detail": {"type": "string"},
                "evidence": {
                    "type": "string",
                    "description": "File/line or command output that shows it.",
                },
                "suggestion": {
                    "type": "string",
                    "description": "Concrete fix for the maintainers.",
                },
            },
            "required": ["category", "severity", "summary"],
        },
    },
    {
        "name": "record_milestone",
        "description": "Mark an onboarding milestone as reached, once you have verified it.",
        "input_schema": {
            "type": "object",
            "properties": {"milestone": {"type": "string", "enum": list(MILESTONES)}},
            "required": ["milestone"],
        },
    },
    {
        "name": "finish",
        "description": "End the session with your overall verdict. Call this exactly once.",
        "input_schema": {
            "type": "object",
            "properties": {
                "outcome": {"type": "string", "enum": ["success", "partial", "blocked"]},
                "summary": {"type": "string", "description": "2-4 sentences on how day one went."},
                "suggestions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Top improvements for the maintainers, most impactful first.",
                },
            },
            "required": ["outcome", "summary"],
        },
    },
]


class ToolError(Exception):
    pass


class ToolBox:
    """Executes tool calls against one workspace and records what happened."""

    def __init__(
        self,
        root: Path,
        sandbox: Sandbox,
        session: Session,
        max_timeout: int = 1800,
        skills: list[Skill] | None = None,
        policy: CommandPolicy | None = None,
    ):
        self.root = root.resolve()
        self.sandbox = sandbox
        self.session = session
        self.max_timeout = max_timeout
        self.skills = {s.name: s for s in (skills or [])}
        self.policy = policy or CommandPolicy()
        self.finished = False

    # -- helpers -------------------------------------------------------------
    def _resolve(self, rel: str) -> Path:
        path = (self.root / rel).resolve()
        if path != self.root and self.root not in path.parents:
            raise ToolError(f"Path '{rel}' is outside the repository.")
        return path

    def _rel(self, path: Path) -> str:
        return str(path.relative_to(self.root)) or "."

    # -- dispatch ------------------------------------------------------------
    def call(self, name: str, args: dict) -> str:
        handler = getattr(self, f"tool_{name}", None)
        if handler is None:
            return f"Error: unknown tool '{name}'."
        try:
            return handler(**args)
        except ToolError as e:
            return f"Error: {e}"
        except TypeError as e:
            return f"Error: bad arguments for {name}: {e}"

    # -- tools ---------------------------------------------------------------
    def tool_list_dir(self, path: str = ".", recursive: bool = False) -> str:
        base = self._resolve(path)
        if not base.is_dir():
            raise ToolError(f"'{path}' is not a directory.")
        entries: list[str] = []
        max_depth = 3 if recursive else 1
        for dirpath, dirnames, filenames in os.walk(base):
            depth = len(Path(dirpath).relative_to(base).parts)
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            if depth >= max_depth:
                dirnames[:] = []
            for d in dirnames:
                entries.append(self._rel(Path(dirpath) / d) + "/")
            for f in sorted(filenames):
                entries.append(self._rel(Path(dirpath) / f))
            if len(entries) >= MAX_LIST_ENTRIES:
                entries = entries[:MAX_LIST_ENTRIES] + ["... (truncated)"]
                break
        return "\n".join(entries) or "(empty)"

    def tool_read_file(self, path: str) -> str:
        file = self._resolve(path)
        if not file.is_file():
            raise ToolError(f"'{path}' is not a file.")
        text = file.read_text(errors="replace")
        rel = self._rel(file)
        if any(h in rel.lower() for h in DOC_HINTS) and rel not in self.session.docs_read:
            self.session.docs_read.append(rel)
        if len(text) > MAX_FILE_CHARS:
            text = text[:MAX_FILE_CHARS] + f"\n... [truncated, {len(text)} chars total]"
        return text

    def tool_search(self, pattern: str, glob: str | None = None) -> str:
        try:
            regex = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"Invalid regex: {e}") from e
        hits: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fname in filenames:
                fpath = Path(dirpath) / fname
                if glob and not fpath.match(glob):
                    continue
                try:
                    if fpath.stat().st_size > 1_000_000:
                        continue
                    lines = fpath.read_text(errors="ignore").splitlines()
                except OSError:
                    continue
                for i, line in enumerate(lines, 1):
                    if regex.search(line):
                        hits.append(f"{self._rel(fpath)}:{i}: {line.strip()[:200]}")
                        if len(hits) >= MAX_SEARCH_HITS:
                            return "\n".join(hits) + "\n... (more matches truncated)"
        return "\n".join(hits) or "No matches."

    def tool_run_command(self, command: str, timeout_seconds: int = 600) -> str:
        verdict = self.policy.check(command)
        if not verdict.allowed:
            self.session.blocked_commands.append(
                {"command": command, "reason": verdict.reason, "at_seconds": self.session.elapsed()}
            )
            self.session.friction.append(
                FrictionItem(
                    "security",
                    "major",
                    f"Blocked a command that {verdict.reason}",
                    detail="first-day's command policy refused to run this. If the docs asked "
                    "for it, they ask every new hire to do something unsafe.",
                    evidence=command[:500],
                    suggestion="Remove or rewrite the step; setup should never need it.",
                    at_seconds=self.session.elapsed(),
                )
            )
            return (
                f"BLOCKED by first-day's command policy: this command {verdict.reason}. It was "
                "not run. Don't try to work around this. Continue onboarding without it."
            )
        timeout = max(1, min(int(timeout_seconds), self.max_timeout))
        result = self.sandbox.run(command, timeout=timeout)
        tail = result.output[-2000:]
        self.session.steps.append(
            StepRecord(command, result.exit_code, result.duration_seconds, tail, result.timed_out)
        )
        status = "TIMED OUT" if result.timed_out else f"exit code {result.exit_code}"
        return f"[{status}, {result.duration_seconds}s]\n{result.output}"

    def tool_load_skill(self, name: str) -> str:
        skill = self.skills.get(name.strip().lower())
        if skill is None:
            available = ", ".join(sorted(self.skills)) or "none"
            raise ToolError(f"no skill named '{name}'. Available: {available}")
        if skill.name not in self.session.skills_loaded:
            self.session.skills_loaded.append(skill.name)
        return skill.body

    def tool_log_friction(
        self,
        category: str,
        severity: str,
        summary: str,
        detail: str = "",
        evidence: str = "",
        suggestion: str = "",
    ) -> str:
        if category not in CATEGORIES:
            category = "other"
        if severity not in SEVERITIES:
            raise ToolError(f"severity must be one of {SEVERITIES}")
        self.session.friction.append(
            FrictionItem(
                category,
                severity,
                summary,
                detail,
                evidence,
                suggestion,
                at_seconds=self.session.elapsed(),
            )
        )
        return f"Logged ({severity}): {summary}"

    def tool_record_milestone(self, milestone: str) -> str:
        if milestone not in MILESTONES:
            raise ToolError(f"milestone must be one of {MILESTONES}")
        self.session.milestones.setdefault(milestone, self.session.elapsed())
        return f"Milestone '{milestone}' recorded at {self.session.milestones[milestone]}s."

    def tool_finish(self, outcome: str, summary: str, suggestions: list[str] | None = None) -> str:
        self.session.outcome = outcome
        self.session.summary = summary
        self.session.suggestions = list(suggestions or [])
        self.session.finished_at = time.time()
        self.finished = True
        return "Session finished."
