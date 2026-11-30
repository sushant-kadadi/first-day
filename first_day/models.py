"""Data recorded during an onboarding session."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field

SEVERITIES = ("blocker", "major", "minor", "nit")
CATEGORIES = (
    "missing_docs",
    "wrong_docs",
    "missing_dependency",
    "environment",
    "build_failure",
    "test_failure",
    "unclear_instructions",
    "slow_step",
    "other",
)
MILESTONES = ("dependencies_installed", "build_passed", "tests_passed", "app_running")


@dataclass
class FrictionItem:
    """Something that slowed down or blocked a new engineer."""

    category: str
    severity: str
    summary: str
    detail: str = ""
    evidence: str = ""
    suggestion: str = ""
    at_seconds: float = 0.0


@dataclass
class StepRecord:
    """A command the agent ran while following the setup docs."""

    command: str
    exit_code: int
    duration_seconds: float
    output_tail: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


@dataclass
class Session:
    """Everything that happened during one onboarding run."""

    target: str
    model: str
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    steps: list[StepRecord] = field(default_factory=list)
    friction: list[FrictionItem] = field(default_factory=list)
    milestones: dict[str, float] = field(default_factory=dict)
    docs_read: list[str] = field(default_factory=list)
    outcome: str = "incomplete"  # success | partial | blocked | incomplete
    summary: str = ""
    suggestions: list[str] = field(default_factory=list)
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def elapsed(self) -> float:
        end = self.finished_at or time.time()
        return round(end - self.started_at, 1)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["elapsed_seconds"] = self.elapsed()
        data["steps"] = [dict(asdict(s), ok=s.ok) for s in self.steps]
        return data
