"""Data recorded during an onboarding session."""

from __future__ import annotations

import os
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
    "security",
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
    cache_read_tokens: int = 0
    skills_loaded: list[str] = field(default_factory=list)
    blocked_commands: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)  # one entry per model turn

    def elapsed(self) -> float:
        end = self.finished_at or time.time()
        return round(end - self.started_at, 1)

    def cost_usd(self) -> float:
        """Estimated API spend. Prices are $/million tokens; override per model with
        FIRST_DAY_PRICE_IN / FIRST_DAY_PRICE_OUT. Cache reads bill at 10% of input."""
        pin = float(os.environ.get("FIRST_DAY_PRICE_IN", "3"))
        pout = float(os.environ.get("FIRST_DAY_PRICE_OUT", "15"))
        cost = (
            self.input_tokens * pin + self.cache_read_tokens * pin * 0.1 + self.output_tokens * pout
        ) / 1e6
        return round(cost, 4)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["elapsed_seconds"] = self.elapsed()
        data["estimated_cost_usd"] = self.cost_usd()
        data["steps"] = [dict(asdict(s), ok=s.ok) for s in self.steps]
        return data
