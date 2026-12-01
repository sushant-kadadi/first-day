"""The common shape for all metrics first-day produces."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field

# Where a number came from. Keeping this explicit stops a proxy metric from
# being mistaken for the real thing on a dashboard.
SOURCES = ("onboarding", "system", "proxy", "survey")


@dataclass
class Metric:
    name: str  # stable id, e.g. "dora.deployment_frequency"
    value: float | None
    unit: str  # "per_week", "hours", "ratio", "count", "score"
    framework: str  # "dora" | "space" | "core4" | "onboarding"
    dimension: str  # e.g. "speed", "efficiency_and_flow"
    source: str = "system"
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MetricsSnapshot:
    """A set of metrics for one repository at one point in time."""

    repo: str
    window_days: int | None = None
    collected_at: float = field(default_factory=time.time)
    metrics: list[Metric] = field(default_factory=list)

    def add(self, *metrics: Metric) -> None:
        self.metrics.extend(metrics)

    def get(self, name: str) -> Metric | None:
        return next((m for m in self.metrics if m.name == name), None)

    def value(self, name: str) -> float | None:
        m = self.get(name)
        return m.value if m else None

    def merge(self, other: MetricsSnapshot) -> MetricsSnapshot:
        names = {m.name for m in other.metrics}
        merged = MetricsSnapshot(self.repo, other.window_days or self.window_days)
        merged.metrics = [m for m in self.metrics if m.name not in names] + list(other.metrics)
        return merged

    def to_dict(self) -> dict:
        return {
            "repo": self.repo,
            "window_days": self.window_days,
            "collected_at": self.collected_at,
            "metrics": [m.to_dict() for m in self.metrics],
        }

    @classmethod
    def from_dict(cls, data: dict) -> MetricsSnapshot:
        snap = cls(data["repo"], data.get("window_days"), data.get("collected_at", time.time()))
        snap.metrics = [Metric(**m) for m in data.get("metrics", [])]
        return snap
